"""Operations keep a consistent state after the IR conversion and the SSA pass."""

from crytic_compile.utils.zip import load_from_zip

from slither import Slither
from slither.core.declarations import FunctionContract
from slither.slithir.operations import Assignment, EventCall, InternalCall, Operation
from tests.unit.slithir.text.corpus import CORPUS, latest_corpus_zips


def _operations(zip_prefix: str, ssa: bool) -> list[Operation]:
    zip_name = next(z for z in latest_corpus_zips() if z.startswith(zip_prefix))
    slither = Slither(load_from_zip(str(CORPUS / zip_name))[0])
    return [
        ir
        for unit in slither.compilation_units
        for function in unit.functions_and_modifiers
        for node in function.nodes
        for ir in (node.irs_ssa if ssa else node.irs)
    ]


def test_assignment_variables_follow_the_ssa_lvalue() -> None:
    assignments = [
        ir for ir in _operations("assignment-0.4.7.sol", True) if isinstance(ir, Assignment)
    ]
    assert assignments
    for ir in assignments:
        assert ir.variables == [ir.lvalue, ir.rvalue]


def test_event_names_are_strings() -> None:
    events = [ir for ir in _operations("emit-0.5.0.sol", False) if isinstance(ir, EventCall)]
    assert events
    assert all(isinstance(ir.name, str) for ir in events)


def test_internal_call_names_match_the_resolved_function() -> None:
    # The call goes through an import alias (import "./x.sol" as Helper; Helper._require(...))
    calls = [
        ir
        for ir in _operations("top-level-import-bis-0.7.1.sol", False)
        if isinstance(ir, InternalCall)
    ]
    assert calls
    for ir in calls:
        assert ir.function is not None
        assert ir.function_candidates is None
        assert ir.function_name == ir.function.name
        expected = (
            ir.function.contract_declarer.name if isinstance(ir.function, FunctionContract) else ""
        )
        assert ir.contract_name == expected
