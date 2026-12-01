from collections.abc import Callable
from pathlib import Path

import pytest

from slither import Slither
from slither.analyses.storage_pointer import (
    call_site_state_reads,
    call_site_state_writes,
    points_to_paths,
)
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import Assignment, InternalCall, LibraryCall
from tests.utils import find_contract, find_function


# Their facts are annotated in the sources and checked by tests/unit/analyses/test_ui.py
TEST_DATA_DIR = Path(__file__).resolve().parent.parent / "ui" / "storage_pointer"


def _slither(solc_binary_path: Callable[[str], str], name: str, version: str = "0.8.28") -> Slither:
    return Slither(Path(TEST_DATA_DIR, name).as_posix(), solc=solc_binary_path(version))


def _names(variables: list[StateVariable] | frozenset[StateVariable]) -> set[str]:
    return {v.canonical_name for v in variables}


@pytest.fixture(name="libraries")
def fixture_libraries(solc_binary_path) -> Slither:
    return _slither(solc_binary_path, "libraries.sol")


def test_shared_library_writes_only_the_callers_state(libraries: Slither) -> None:
    """The per-function writes are annotated in libraries.sol; the contract's union too."""
    contract_a = find_contract(libraries, "A")
    assert "B.sb" not in _names(contract_a.all_state_variables_written)


def test_call_site_api(libraries: Slither) -> None:
    via_return = find_function(find_contract(libraries, "A"), "viaReturn(bool)")
    pick = [ir for ir in via_return.slithir_operations if isinstance(ir, LibraryCall)][0]
    assert call_site_state_writes(via_return, pick) == frozenset()
    assert _names(call_site_state_reads(via_return, pick)) == set()

    via_using = find_function(find_contract(libraries, "A"), "viaUsing(uint256)")
    set_a = [ir for ir in via_using.slithir_operations if isinstance(ir, LibraryCall)][0]
    assert _names(call_site_state_writes(via_using, set_a)) == {"A.sa"}

    via_recursion = find_function(find_contract(libraries, "A"), "viaRecursion(uint256)")
    walk = [ir for ir in via_recursion.slithir_operations if isinstance(ir, InternalCall)][0]
    assert _names(call_site_state_writes(via_recursion, walk)) == {"A.tail"}


def test_a_load_does_not_return_what_a_field_holds(solc_binary_path) -> None:
    """`reserves[i]` holds the element, not the strings stored in its fields: in a loop
    the struct then pointed to the strings, and the dependency analysis nested the
    struct's fields under each string field (UiPoolDataProviderV3 on Aave)."""
    names = find_function(_slither(solc_binary_path, "memory_loads.sol"), "names(uint256)")
    [load] = [
        ir
        for ir in names.slithir_ssa_operations
        if isinstance(ir, Assignment) and ir.lvalue.name == "reserve"
    ]
    labels = {str(path) for path in points_to_paths(names, load.lvalue)}
    assert labels == {"alloc(names:TMP_1)[i_2]"}
