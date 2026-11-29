from collections.abc import Callable
from pathlib import Path

import pytest

from slither import Slither
from slither.analyses.access_path import Field, ParamRoot, param_path
from slither.analyses.storage_pointer import (
    call_site_state_reads,
    call_site_state_writes,
    storage_pointer_result,
)
from slither.core.declarations import Contract, Function
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import EventCall, InternalCall, LibraryCall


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


def _state_variable(contract: Contract, name: str) -> StateVariable:
    variable = contract.get_state_variable_from_name(name)
    assert variable is not None, name
    return variable


def _names(variables: list[StateVariable] | frozenset[StateVariable]) -> set[str]:
    return {v.canonical_name for v in variables}


@pytest.fixture(name="local_pointers")
def fixture_local_pointers(solc_binary_path) -> Contract:
    return _contract(_slither(solc_binary_path, "local_pointers.sol"), "LocalPointers")


@pytest.fixture(name="libraries")
def fixture_libraries(solc_binary_path) -> Slither:
    return _slither(solc_binary_path, "libraries.sol")


def test_pointer_written_through_is_not_a_local_write(local_pointers: Contract) -> None:
    via_mapping = _function(local_pointers, "viaMapping(uint256)")
    item = via_mapping.get_local_variable_from_name("item")
    assert item is not None
    write_node = [n for n in via_mapping.nodes if "item.a = 1" in str(n)][0]
    assert item not in write_node.local_variables_written
    assert item not in write_node.variables_written
    assert {v.name for v in write_node.state_variables_written} == {"items"}

    repoint = _function(local_pointers, "repointOnly()")
    pointer = repoint.get_local_variable_from_name("p")
    assert pointer in repoint.variables_written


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


def test_summaries(libraries: Slither) -> None:
    library = _contract(libraries, "L")
    set_a_function = _function(library, "setA(L.S,uint256)")
    set_a = storage_pointer_result(set_a_function)
    assert set_a is not None
    # Field-sensitive: setA writes s.a, not the whole struct
    assert set_a.summary.writes == frozenset({param_path(set_a_function, 0).extend(Field("a"))})
    assert set_a.summary.write_dependencies == {ParamRoot(set_a_function, 0): frozenset({1})}

    pick_function = _function(library, "pick(L.S,L.S,bool)")
    pick = storage_pointer_result(pick_function)
    assert pick is not None
    first, second = param_path(pick_function, 0), param_path(pick_function, 1)
    assert pick.summary.returns == (frozenset({first, second}),)
    assert pick.summary.writes == frozenset()


def test_library_effects_are_visible_to_callers(solc_binary_path) -> None:
    source = Path(TEST_DATA_DIR, "library_effects.sol").as_posix()
    slither = Slither(source, solc=solc_binary_path("0.8.28"))
    contract = _contract(slither, "Vault")
    for full_name in ("notify(uint256)", "notifyPublic(uint256)"):
        f = _function(contract, full_name)
        operations = f.all_slithir_operations()
        assert any(isinstance(ir, EventCall) for ir in operations)
        external = [ir for _, ir in f.all_high_level_calls() if not isinstance(ir, LibraryCall)]
        assert [ir.function_name for ir in external] == ["hook"]


def test_global_using_for_and_user_defined_operators(solc_binary_path) -> None:
    contract = _contract(_slither(solc_binary_path, "global_using_for.sol"), "Ledger")
    deposit = _function(contract, "deposit(Fixed)")
    calls = [ir for ir in deposit.slithir_operations if isinstance(ir, LibraryCall)]
    assert [ir.function_name for ir in calls] == ["credit"]

    total = _function(contract, "total()")
    operators = [ir for ir in total.slithir_operations if isinstance(ir, InternalCall)]
    assert [str(ir.function) for ir in operators] == ["add"]
