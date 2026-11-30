"""Analyses and detectors give the same results on IR rebuilt from text as on the IR of the
compiler's AST."""

from pathlib import Path
from typing import Any

import pytest
from crytic_compile.utils.zip import load_from_zip

from slither import Slither
from slither.analyses.data_dependency.data_dependency import get_all_dependencies
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Contract, Function, FunctionContract
from slither.detectors import all_detectors
from slither.detectors.abstract_detector import AbstractDetector
from slither.slithir.text import build_compilation_unit, print_compilation_unit
from tests.e2e.detectors.test_detectors import ALL_TESTS, TEST_DATA_DIR, id_test
from tests.e2e.detectors.test_detectors import Test as DetectorTest
from tests.unit.slithir.text.corpus import CORPUS, latest_corpus_zips


def _dependencies(context: Contract | Function) -> list[str]:
    dependencies = get_all_dependencies(context)
    return sorted(f"{k}<-{sorted(str(v) for v in values)}" for k, values in dependencies.items())


def _analyses(unit: SlitherCompilationUnit) -> dict[str, list[str]]:
    """Read/write sets, calls and data dependencies (without SSA names, which are not stable)."""
    summary: dict[str, list[str]] = {
        "functions": sorted(f.canonical_name for f in unit.functions_and_modifiers)
    }
    for contract in unit.contracts:
        summary[contract.name] = _dependencies(contract)
    for function in unit.functions_and_modifiers:
        owner = function.contract.name if isinstance(function, FunctionContract) else ""
        key = f"{owner}/{function.canonical_name}"
        summary[key + ":read"] = sorted(str(v) for v in function.variables_read)
        summary[key + ":written"] = sorted(str(v) for v in function.variables_written)
        summary[key + ":calls"] = sorted(str(ir.function) for ir in function.internal_calls)
        summary[key + ":external"] = sorted(str(ir) for _, ir in function.high_level_calls)
        if isinstance(function, FunctionContract):
            # Data dependency is only computed for the functions of contracts
            summary[key + ":dependencies"] = _dependencies(function)
    return summary


@pytest.mark.parametrize("zip_name", latest_corpus_zips())
def test_analyses_match_on_rebuilt_ir(zip_name: str) -> None:
    compilation = load_from_zip(str(CORPUS / zip_name))[0]
    slither = Slither(compilation, solc_force_legacy_json="legacy" in zip_name)
    for unit in slither.compilation_units:
        rebuilt = build_compilation_unit(print_compilation_unit(unit), zip_name)
        assert _analyses(rebuilt) == _analyses(unit)


# Detectors that read what the text does not keep: they cannot run on IR alone
_NOT_IN_TEXT: dict[type[AbstractDetector], str] = {
    all_detectors.ConstantPragma: "pragma directives",
    all_detectors.IncorrectSolc: "pragma directives",
    all_detectors.RightToLeftOverride: "source text",
    all_detectors.ProtectedVariables: "NatSpec comments",
    all_detectors.CacheArrayLength: "AST expressions",
    all_detectors.CouldBeConstant: "AST expressions of state variable initializers",
    all_detectors.CouldBeImmutable: "AST expressions of state variable initializers",
    all_detectors.DeprecatedStandards: "AST expressions",
    all_detectors.EvaluationOrder: "AST expressions",
    all_detectors.FunctionInitializedState: "AST expressions",
    all_detectors.IncorrectUnaryExpressionDetection: "AST expressions",
    all_detectors.OptimismDeprecation: "AST expressions",
    all_detectors.RedundantStatements: "AST expressions",
    all_detectors.UnusedImport: "import directives",
}
# Programs that test `// slither-disable` comments, which the text does not keep
_COMMENT_PROGRAMS = {"comment.sol", "reentrancy_filtered_comments.sol"}

# Findings that differ on rebuilt IR: what the text loses
_DIVERGES: dict[str, str] = {
    "ABIEncoderV2Array-0.4.25-storage_ABIEncoderV2_array.sol": "the compiler version",
    "ABIEncoderV2Array-0.5.9-storage_ABIEncoderV2_array.sol": "the compiler version",
    "ConstantFunctionsAsm-0.4.25-constant.sol": "the compiler version",
    "ReturnInsteadOfLeave-0.8.10-incorrect_return.sol": "Function.contains_assembly",
    "ShiftParameterMixup-0.6.11-shift_parameter_mixup.sol": "Function.contains_assembly",
    "ShiftParameterMixup-0.7.6-shift_parameter_mixup.sol": "Function.contains_assembly",
    "IncorrectUsingFor-0.8.17-IncorrectUsingForTopLevel.sol": "top-level using-for directives",
    "ShiftParameterMixup-0.8.28-shift_yul_operands.sol": "Node.is_yul",
    "IncorrectOperatorExponentiation-0.8.28-incorrect_exp_yul.sol": "Node.is_yul",
    "ExternalFunction-0.4.25-external_function_3.sol": "which contracts are abstract",
    "ExternalFunction-0.5.16-external_function_3.sol": "which contracts are abstract",
    "ExternalFunction-0.4.25-external_function_abstract.sol": "which contracts are abstract",
    "ExternalFunction-0.6.8-external_function_abstract.sol": "which contracts are abstract",
    "DeadCode-0.8.0-dead-code.sol": "one finding is reported twice",
    "DeadCode-0.8.0-function_values.sol": "functions referenced as values",
    "ReentrancyEth-0.4.25-DAO.sol": "the nodes of one finding",
    **{
        f"MsgValueInLoop-{version}-msg_value_loop.sol": "a false positive in good2"
        for version in ("0.4.25", "0.5.16", "0.6.11", "0.7.6", "0.8.0")
    },
}


def _rebuilt_ir_cases() -> list[object]:
    cases: list[object] = []
    for test_item in ALL_TESTS:
        if test_item.detector in _NOT_IN_TEXT or test_item.test_file in _COMMENT_PROGRAMS:
            continue
        name = id_test(test_item)
        marks = []
        if name in _DIVERGES:
            reason = f"the rebuilt IR loses {_DIVERGES[name]}"
            marks = [pytest.mark.xfail(strict=True, reason=reason)]
        cases.append(pytest.param(test_item, id=name, marks=marks))
    return cases


def _element(element: dict[str, Any]) -> str:
    """A finding's element without its source mapping, which points into the text when rebuilt"""
    if element["type"] == "node":
        # A node is named by its expression, which the text does not keep: name its function
        return f"node in {element['type_specific_fields']['parent']['name']}"
    return f"{element['type']} {element['name']}"


def _findings(slither: Slither, test_item: DetectorTest) -> list[str]:
    slither.register_detector(test_item.detector)
    return sorted(
        f"{result['check']}: {sorted(_element(e) for e in result['elements'])}"
        for results in slither.run_detectors()
        for result in results
    )


@pytest.mark.parametrize("test_item", _rebuilt_ir_cases())
def test_detectors_match_on_rebuilt_ir(test_item: DetectorTest, tmp_path: Path) -> None:
    """Each detector finds the same issues in its e2e test program from the IR rebuilt from text"""
    directory = Path(TEST_DATA_DIR, test_item.detector.ARGUMENT, test_item.solc_ver)
    zip_path = directory / f"{test_item.test_file}-{test_item.solc_ver}.zip"
    original = Slither(load_from_zip(str(zip_path))[0])
    text_path = tmp_path / "program.slithir"
    text_path.write_text("".join(print_compilation_unit(u) for u in original.compilation_units))
    expected = _findings(original, test_item)
    assert _findings(Slither(str(text_path)), test_item) == expected
