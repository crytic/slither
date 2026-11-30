"""The analysis manager: computed on first request, cached, invalidated on request."""

import pytest

from slither.analyses.data_dependency.data_dependency import (
    DATA_DEPENDENCY,
    KEY_SSA,
    is_dependent,
)
from slither.analyses.manager import Analysis
from slither.analyses.storage_pointer import STORAGE_POINTERS
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.exceptions import SlitherException
from slither.slithir.text import load_slithir_file
from tests.unit.slithir.text.corpus import TEST_DATA

VAULT = TEST_DATA / "vault.slithir"


def _counting(name: str) -> tuple[Analysis[int], list[SlitherCompilationUnit]]:
    calls: list[SlitherCompilationUnit] = []

    def compute(unit: SlitherCompilationUnit) -> int:
        calls.append(unit)
        return len(calls)

    return Analysis(name, compute), calls


def test_computed_once_and_cached() -> None:
    unit = load_slithir_file(VAULT)
    analysis, calls = _counting("test-counting")
    assert not unit.analyses.is_cached(analysis)
    assert unit.analyses.get(analysis) == 1
    assert unit.analyses.get(analysis) == 1
    assert calls == [unit]
    assert unit.analyses.is_cached(analysis)


def test_invalidate_recomputes() -> None:
    unit = load_slithir_file(VAULT)
    analysis, calls = _counting("test-invalidate")
    unit.analyses.get(analysis)
    unit.analyses.invalidate(analysis)
    assert not unit.analyses.is_cached(analysis)
    assert unit.analyses.get(analysis) == 2
    assert len(calls) == 2


def test_cyclic_requests_fail() -> None:
    unit = load_slithir_file(VAULT)
    first: list[Analysis[None]] = []
    second = Analysis("test-second", lambda u: u.analyses.get(first[0]))
    first.append(Analysis("test-first", lambda u: u.analyses.get(second)))
    with pytest.raises(SlitherException, match="test-first -> test-second -> test-first"):
        unit.analyses.get(first[0])


def test_context_key_filled_by_two_analyses_fails() -> None:
    with pytest.raises(SlitherException, match="both fill the context key"):
        Analysis("test-duplicate", lambda _u: None, context_keys=(KEY_SSA,))


def test_loading_computes_no_analysis() -> None:
    unit = load_slithir_file(VAULT)
    assert not unit.analyses.is_cached(DATA_DEPENDENCY)
    assert not unit.analyses.is_cached(STORAGE_POINTERS)


def test_data_dependency_api_requests_the_analysis() -> None:
    unit = load_slithir_file(VAULT)
    vault = unit.contracts[0]
    withdraw = vault.get_function_from_signature("withdraw(uint256)")
    assert withdraw is not None
    balance = withdraw.get_local_variable_from_name("balance")
    balances = vault.get_state_variable_from_name("balances")
    assert balance is not None and balances is not None
    assert is_dependent(balance, balances, withdraw)
    assert unit.analyses.is_cached(DATA_DEPENDENCY)


def test_reading_a_context_key_requests_the_analysis() -> None:
    unit = load_slithir_file(VAULT)
    vault = unit.contracts[0]
    assert KEY_SSA in vault.context
    assert unit.analyses.is_cached(DATA_DEPENDENCY)


def test_read_write_sets_request_the_storage_pointers() -> None:
    unit = load_slithir_file(VAULT)
    withdraw = unit.contracts[0].get_function_from_signature("withdraw(uint256)")
    assert withdraw is not None and withdraw.read_write_pending
    assert [v.name for v in withdraw.state_variables_written] == ["balances"]
    assert unit.analyses.is_cached(STORAGE_POINTERS)
    assert not withdraw.read_write_pending
