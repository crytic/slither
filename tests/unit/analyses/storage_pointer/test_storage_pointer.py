from collections.abc import Callable
from pathlib import Path

import pytest

from slither import Slither
from slither.analyses.storage_pointer import (
    call_site_state_reads,
    call_site_state_writes,
)
from slither.core.declarations import Contract, Function
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import InternalCall, LibraryCall


# Their facts are annotated in the sources and checked by tests/unit/analyses/test_ui.py
TEST_DATA_DIR = Path(__file__).resolve().parent.parent / "ui" / "storage_pointer"


def _slither(solc_binary_path: Callable[[str], str], name: str, version: str = "0.8.28") -> Slither:
    return Slither(Path(TEST_DATA_DIR, name).as_posix(), solc=solc_binary_path(version))


def _contract(slither: Slither, name: str) -> Contract:
    return slither.get_contract_from_name(name)[0]


def _function(contract: Contract, full_name: str) -> Function:
    function = contract.get_function_from_full_name(full_name)
    assert function is not None, full_name
    return function


def _names(variables: list[StateVariable] | frozenset[StateVariable]) -> set[str]:
    return {v.canonical_name for v in variables}


@pytest.fixture(name="libraries")
def fixture_libraries(solc_binary_path) -> Slither:
    return _slither(solc_binary_path, "libraries.sol")


def test_shared_library_writes_only_the_callers_state(libraries: Slither) -> None:
    """The per-function writes are annotated in libraries.sol; the contract's union too."""
    contract_a = _contract(libraries, "A")
    assert "B.sb" not in _names(contract_a.all_state_variables_written)


def test_call_site_api(libraries: Slither) -> None:
    via_return = _function(_contract(libraries, "A"), "viaReturn(bool)")
    pick = [ir for ir in via_return.slithir_operations if isinstance(ir, LibraryCall)][0]
    assert call_site_state_writes(pick) == frozenset()
    assert _names(call_site_state_reads(pick)) == set()

    via_using = _function(_contract(libraries, "A"), "viaUsing(uint256)")
    set_a = [ir for ir in via_using.slithir_operations if isinstance(ir, LibraryCall)][0]
    assert _names(call_site_state_writes(set_a)) == {"A.sa"}

    via_recursion = _function(_contract(libraries, "A"), "viaRecursion(uint256)")
    walk = [ir for ir in via_recursion.slithir_operations if isinstance(ir, InternalCall)][0]
    assert _names(call_site_state_writes(walk)) == {"A.tail"}
