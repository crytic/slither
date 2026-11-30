"""Build compilation units from hand-written SlithIR and analyze them without a compiler."""

import inspect
import shutil
from pathlib import Path
from types import ModuleType
from typing import TypeVar

import pytest

from slither import Slither
from slither.analyses.data_dependency.data_dependency import is_dependent, is_dependent_ssa
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.detectors import all_detectors
from slither.detectors.abstract_detector import AbstractDetector
from slither.detectors.reentrancy.reentrancy_eth import ReentrancyEth
from slither.printers import all_printers
from slither.printers.abstract_printer import AbstractPrinter
from slither.slithir.operations import HighLevelCall, OperationWithLValue, Phi
from slither.slithir.text import build_compilation_unit, load_slithir_file, print_compilation_unit
from slither.slithir.text.lexer import IRTextSyntaxError
from slither.slithir.text.symbols import IRTextBuildError
from slither.slithir.utils.ssa_form import block_parameters
from slither.slithir.utils.ssa_verifier import verify_function_ssa
from slither.slithir.variables import StateIRVariable
from tests.unit.slithir.text.corpus import TEST_DATA


VAULT = TEST_DATA / "vault.slithir"
T = TypeVar("T")


def _node(function: Function, node_id: int) -> Node:
    return next(n for n in function.nodes if n.node_id == node_id)


def test_data_dependency_on_hand_written_ir() -> None:
    compilation_unit = load_slithir_file(VAULT)
    vault = compilation_unit.contracts[0]
    withdraw = vault.get_function_from_signature("withdraw(uint256)")
    assert withdraw is not None
    balance = withdraw.get_local_variable_from_name("balance")
    balances = vault.get_state_variable_from_name("balances")
    total = vault.get_state_variable_from_name("total")
    assert balance is not None and balances is not None and total is not None
    assert is_dependent(balance, balances, withdraw)
    assert not is_dependent(balance, total, withdraw)
    assert [v.name for v in withdraw.state_variables_written] == ["balances"]


def test_dominators_on_hand_written_ir() -> None:
    withdraw = (
        load_slithir_file(VAULT).contracts[0].get_function_from_signature("withdraw(uint256)")
    )
    assert withdraw is not None
    end_if = _node(withdraw, 6)
    assert end_if.type is NodeType.ENDIF
    assert end_if.immediate_dominator is _node(withdraw, 2)
    assert {n.node_id for n in end_if.dominators} == {0, 1, 2, 6}
    assert {n.node_id for n in _node(withdraw, 3).dominance_frontier} == {6}


def test_ssa_is_generated_for_hand_written_ir() -> None:
    deposit = load_slithir_file(VAULT).contracts[0].get_function_from_signature("deposit()")
    assert deposit is not None
    written = [ir.lvalue for ir in _node(deposit, 2).irs_ssa if isinstance(ir, OperationWithLValue)]
    assert written
    assert all(isinstance(v, StateIRVariable) and v.index > 0 for v in written)


def test_given_ssa_is_kept() -> None:
    compilation_unit = load_slithir_file(TEST_DATA / "counter_ssa.slithir")
    bump = compilation_unit.contracts[0].functions[0]
    join = _node(bump, 3)
    [merged] = join.ssa_block_params
    assert [[str(v) for v in _node(bump, n).ssa_jump_args(join) or []] for n in (1, 2)] == [
        ["count_1"],
        ["count_2"],
    ]
    [param] = block_parameters(join)
    assert param.lvalue is merged
    assert sorted(str(v) for v in param.read) == ["count_1", "count_2"]
    assert verify_function_ssa(bump) == []
    result = _node(bump, 4).irs_ssa[0].read[0]
    assert isinstance(result, StateIRVariable) and result.index == 3
    step = bump.parameters_ssa[0]
    assert is_dependent_ssa(result, step, bump)
    # The file is in the printer's canonical form, apart from comments and blank lines
    lines = (TEST_DATA / "counter_ssa.slithir").read_text().splitlines()
    canonical = [line for line in lines if line.strip() and not line.startswith("//")]
    printed = print_compilation_unit(compilation_unit, ssa=True).splitlines()
    assert [line for line in printed if line.strip()] == canonical


def test_detector_runs_on_hand_written_ir() -> None:
    slither = Slither(str(VAULT))
    slither.register_detector(ReentrancyEth)
    results = [r for detector_results in slither.run_detectors() for r in detector_results]
    assert len(results) == 1
    assert "Reentrancy in Vault.withdraw(uint256)" in results[0]["description"]
    lines = {element["source_mapping"]["filename_relative"] for element in results[0]["elements"]}
    assert lines == {str(VAULT)}


def test_every_detector_and_printer_runs_on_hand_written_ir(tmp_path: Path) -> None:
    path = tmp_path / VAULT.name
    shutil.copy(VAULT, path)
    slither = Slither(str(path))
    for detector in _subclasses(all_detectors, AbstractDetector):
        slither.register_detector(detector)
    for printer in _subclasses(all_printers, AbstractPrinter):
        slither.register_printer(printer)
    assert len(slither.detectors) > 90 and len(slither._printers) > 20
    slither.run_detectors()
    slither.run_printers()


def _subclasses(module: ModuleType, base: type[T]) -> list[type[T]]:
    return [c for _, c in inspect.getmembers(module, inspect.isclass) if issubclass(c, base)]


def test_getter_call_targets_are_typed() -> None:
    text = """slithir.module {version = 1, language = solidity, compiler = "0.8.28"}

slithir.contract @A {
  slithir.state @x : uint256 {visibility = public}
  slithir.func public @f() -> (uint256) {
  ^bb0 entry_point:
    slithir.br ^bb1
  ^bb1 return:
    %0 = slithir.call.external this, "x"() {target = @A.x} : uint256
    %1 = slithir.call.external this, "g"() {target = func @A.g()} : uint256
    slithir.return %0
  }
  slithir.func external @g() -> (uint256) {
  ^bb0 entry_point:
    slithir.exit
  }
}
"""
    f = build_compilation_unit(text).contracts[0].functions[0]
    getter_call, function_call = _node(f, 1).irs[:2]
    assert isinstance(getter_call, HighLevelCall) and isinstance(function_call, HighLevelCall)
    assert getter_call.called_function is None
    assert getter_call.called_getter is not None and getter_call.called_getter.name == "x"
    assert function_call.called_getter is None
    assert function_call.called_function is not None and function_call.called_function.name == "g"


MINIMAL = """slithir.module {version = 1, language = solidity, compiler = "0.8.28"}

slithir.contract @C {
  slithir.state @x : uint256 {visibility = internal}
  slithir.func public @f(%a: uint256) {
  ^bb0 entry_point:
    slithir.br ^bb1
  ^bb1 expression:
    @C.x = slithir.add %a, 1:uint256
    slithir.exit
  }
}
"""


COUNTER_SSA = (TEST_DATA / "counter_ssa.slithir").read_text()


def test_minimal_text_round_trips() -> None:
    assert print_compilation_unit(build_compilation_unit(MINIMAL)) == MINIMAL


@pytest.mark.parametrize("via_ir", [True, False, None])
def test_pipeline_round_trips(via_ir: bool | None) -> None:
    """The header keeps the solc pipeline the IR follows, and omits it when unknown"""
    attribute = "" if via_ir is None else f", via_ir = {str(via_ir).lower()}"
    text = MINIMAL.replace('"0.8.28"}', f'"0.8.28"{attribute}}}')
    unit = build_compilation_unit(text)
    assert unit.via_ir is via_ir
    assert unit.legacy_codegen is (via_ir is not True)
    assert print_compilation_unit(unit) == text


@pytest.mark.parametrize(
    "broken, message",
    [
        (MINIMAL.replace("%a, 1", "%b, 1"), "line 9: unknown local variable %b"),
        (MINIMAL.replace("@C.x =", "@C.y ="), "line 9: unknown state variable @C.y"),
        (MINIMAL.replace("br ^bb1", "br ^bb7"), "unknown node 7"),
        (MINIMAL.replace("%a, 1", "%a#1, 1"), "line 9: %a#1 is only valid in SSA code"),
        (MINIMAL.replace("@x : uint256", "@x : uint257"), "unknown type uint257"),
        (
            MINIMAL.replace("  ^bb1 expression:\n", "  ^bb1 expression:\n  ssa:\n"),
            "add ssa to the slithir.module attributes",
        ),
        (MINIMAL.replace("1:uint256", "1:uint257"), "line 9: unknown elementary type uint257"),
        (MINIMAL.replace("func public @f", "func @f"), "line 5: C.f needs a visibility"),
        (MINIMAL.replace("@C.x =", "@C.x#1 ="), "line 9: @C.x#1 is only valid in SSA code"),
        (
            MINIMAL.replace(
                "slithir.contract @C {", "slithir.const @K : uint256\nslithir.contract @C {"
            ).replace("1:uint256", "@K#1"),
            "line 10: top level variable @K has no SSA version",
        ),
        (
            COUNTER_SSA.replace(
                "@Counter.count#2 = slithir.add @Counter.count#1, %step#0",
                "@Counter.count#2 = slithir.phi_callback(@Counter.count#1)"
                " {nodes = [], callee = 7, base = @Counter.count#1}",
            ),
            "line 22: PHI_CALLBACK: callee 7 is not an SSA operation",
        ),
        (
            COUNTER_SSA.replace("slithir.return @Counter.count#3", "slithir.return @Counter.count"),
            "line 30: @Counter.count needs an SSA index in SSA code",
        ),
    ],
)
def test_build_errors_name_the_line(broken: str, message: str) -> None:
    with pytest.raises(IRTextBuildError, match=message):
        build_compilation_unit(broken)


def test_syntax_errors_name_the_line_and_column() -> None:
    with pytest.raises(IRTextSyntaxError, match="line 9, column 28: expected an operand"):
        build_compilation_unit(MINIMAL.replace("%a, 1:uint256", "%a, )"))
