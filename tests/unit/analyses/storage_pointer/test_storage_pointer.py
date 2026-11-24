from collections.abc import Callable
from pathlib import Path

import pytest

from slither import Slither
from slither.analyses.data_dependency.data_dependency import is_dependent
from slither.analyses.access_path import ParamRoot, param_path
from slither.analyses.storage_pointer.storage_pointer import (
    call_site_state_reads,
    call_site_state_writes,
    points_to,
    storage_pointer_result,
)
from slither.core.declarations import Contract, Function
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import EventCall, InternalCall, LibraryCall


TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"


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


@pytest.mark.parametrize(
    ("function", "written"),
    [
        ("viaMapping(uint256)", {"items"}),
        ("viaNested()", {"outer"}),
        ("viaArrayPointer(uint256)", {"arr"}),
        ("viaDelete()", {"first"}),
        ("viaTernary(bool)", {"first", "second"}),
        ("viaNestedList(uint256)", {"second"}),
        ("repointOnly()", set()),
        ("readThroughPointer()", set()),
    ],
)
def test_local_pointer_writes(local_pointers: Contract, function: str, written: set[str]) -> None:
    f = _function(local_pointers, function)
    assert {v.name for v in f.state_variables_written} == written
    assert {v.name for v in f.all_state_variables_written()} == written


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


def test_points_to(local_pointers: Contract) -> None:
    f = _function(local_pointers, "viaTernary(bool)")
    pointer = f.get_local_variable_from_name("p")
    assert pointer is not None
    assert {v.name for v in points_to(f, pointer)} == {"first", "second"}


def test_reads_through_pointer(local_pointers: Contract) -> None:
    f = _function(local_pointers, "readThroughPointer()")
    assert {v.name for v in f.state_variables_read} == {"items"}


@pytest.mark.parametrize(
    ("function", "written"),
    [
        ("viaUsing(uint256)", {"A.sa"}),
        ("viaPublic(uint256)", {"A.sOther"}),
        ("viaForward(uint256)", {"A.sForward"}),
        ("viaReturn(bool)", {"A.sa", "A.sOther"}),
        ("readOnly()", set()),
        ("viaFreeFunction()", {"A.counter"}),
        ("viaModifier()", {"A.sOther"}),
        ("viaTuple()", {"A.head"}),
        ("viaRecursion(uint256)", {"A.tail"}),
    ],
)
def test_library_and_internal_call_writes(
    libraries: Slither, function: str, written: set[str]
) -> None:
    f = _function(_contract(libraries, "A"), function)
    assert _names(f.all_state_variables_written()) == written


def test_shared_library_is_precise_per_call_site(libraries: Slither) -> None:
    """A library function bound to state variables of several contracts writes, for each
    caller, only the state variable passed at its call sites"""
    contract_a = _contract(libraries, "A")
    contract_b = _contract(libraries, "B")
    library = _contract(libraries, "L")

    set_a = _function(library, "setA(L.S,uint256)")
    assert _names(set_a.state_variables_written) == {"A.sa", "A.sForward", "B.sb"}

    assert _names(_function(contract_a, "viaUsing(uint256)").all_state_variables_written()) == {
        "A.sa"
    }
    assert _names(_function(contract_b, "useB(uint256)").all_state_variables_written()) == {"B.sb"}
    assert "B.sb" not in _names(contract_a.all_state_variables_written)


def test_read_only_library_call(libraries: Slither) -> None:
    read_only = _function(_contract(libraries, "A"), "readOnly()")
    assert _names(read_only.all_state_variables_read()) == {"A.sa"}
    assert read_only.all_state_variables_written() == []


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
    assert set_a.summary.writes == frozenset({param_path(set_a_function, 0)})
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
    assert _names(_function(contract, "notify(uint256)").all_state_variables_written()) == {
        "Vault.box"
    }
    assert _names(_function(contract, "notifyPublic(uint256)").all_state_variables_written()) == {
        "Vault.boxPublic"
    }


@pytest.mark.parametrize(
    ("function", "state_variable"),
    [
        ("viaLocal", "sLocal"),
        ("viaLib", "sLib"),
        ("viaPublic", "sPublic"),
        ("viaInternal", "sInternal"),
        ("viaNested", "sNested"),
    ],
)
def test_data_dependency_through_storage_parameters(
    solc_binary_path, function: str, state_variable: str
) -> None:
    contract = _contract(_slither(solc_binary_path, "data_dependency.sol"), "D")
    f = _function(contract, f"{function}(uint256)")
    variable = _state_variable(contract, state_variable)
    parameter = f.parameters[0]
    assert is_dependent(variable, parameter, f)
    assert is_dependent(variable, parameter, contract)


def test_no_data_dependency_on_unrelated_parameter(solc_binary_path) -> None:
    contract = _contract(_slither(solc_binary_path, "data_dependency.sol"), "D")
    f = _function(contract, "constantOnly(uint256)")
    variable = _state_variable(contract, "sUnrelated")
    assert not is_dependent(variable, f.parameters[0], f)


def test_legacy_storage_pointers(solc_binary_path) -> None:
    contract = _contract(_slither(solc_binary_path, "legacy.sol", "0.4.24"), "Legacy")
    expected = {
        "register(uint256)": {"Legacy.knownValues"},
        "reset()": {"Legacy.otherValues"},
        "bump()": {"Legacy.info"},
    }
    for full_name, written in expected.items():
        assert _names(_function(contract, full_name).all_state_variables_written()) == written


def test_assembly_slot_alias(solc_binary_path) -> None:
    """r.slot := store.slot makes r an alias of store (OpenZeppelin StorageSlot pattern)"""
    contract = _contract(_slither(solc_binary_path, "slot_alias.sol"), "EIP712Like")
    constructor = contract.constructor
    assert constructor is not None
    assert _names(constructor.all_state_variables_written()) == {
        "EIP712Like._name",
        "EIP712Like._nameFallback",
    }


def test_global_using_for_and_user_defined_operators(solc_binary_path) -> None:
    contract = _contract(_slither(solc_binary_path, "global_using_for.sol"), "Ledger")
    deposit = _function(contract, "deposit(Fixed)")
    calls = [ir for ir in deposit.slithir_operations if isinstance(ir, LibraryCall)]
    assert [ir.function_name for ir in calls] == ["credit"]
    assert _names(deposit.all_state_variables_written()) == {"Ledger.treasury"}

    total = _function(contract, "total()")
    operators = [ir for ir in total.slithir_operations if isinstance(ir, InternalCall)]
    assert [str(ir.function) for ir in operators] == ["add"]
    assert total.all_state_variables_written() == []
    assert _names(total.all_state_variables_read()) == {"Ledger.treasury", "Ledger.reserve"}
