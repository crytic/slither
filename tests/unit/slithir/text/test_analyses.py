"""Analyses give the same results on IR rebuilt from text as on the IR of the compiler's AST."""

import pytest
from crytic_compile.utils.zip import load_from_zip

from slither import Slither
from slither.analyses.data_dependency.data_dependency import get_all_dependencies
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Contract, Function, FunctionContract
from slither.slithir.text import build_compilation_unit, print_compilation_unit
from tests.unit.slithir.text.corpus import CORPUS, corpus_params, latest_corpus_zips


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


# Slither's own data dependency on this file differs from run to run: the SSA construction
# iterates over sets of nodes, and a loop-carried dependency (newValue <- newValue in
# _checkpointPushDiff) is found or not depending on that order
NONDETERMINISTIC = "yul-solady.sol-0.8.27-compact.zip"


def _params() -> list[object]:
    reason = "slither's data dependency is not deterministic on this file"
    params = corpus_params([z for z in latest_corpus_zips() if z != NONDETERMINISTIC])
    return [
        *params,
        pytest.param(NONDETERMINISTIC, marks=pytest.mark.xfail(strict=False, reason=reason)),
    ]


@pytest.mark.parametrize("zip_name", _params())
def test_analyses_match_on_rebuilt_ir(zip_name: str) -> None:
    compilation = load_from_zip(str(CORPUS / zip_name))[0]
    slither = Slither(compilation, solc_force_legacy_json="legacy" in zip_name)
    for unit in slither.compilation_units:
        rebuilt = build_compilation_unit(print_compilation_unit(unit), zip_name)
        assert _analyses(rebuilt) == _analyses(unit)
