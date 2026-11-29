"""Solidity types parsed from type names and from the compiler's type strings."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.core.solidity_types import FunctionType
from slither.core.variables.variable import Variable
from slither.solc_parsing.solidity_types.type_parsing import split_array_suffixes

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]

SOURCE = """
contract C {
    function(uint256) external returns (uint256) public ext;
    function(uint256) internal pure returns (uint256) internalPointer;
    function(uint256) returns (uint256) defaultPointer;
    function f() external {
        var a = ext;
        var b = internalPointer;
    }
}
"""


def _types(slither: Slither) -> dict[str, FunctionType]:
    contract = slither.get_contract_from_name("C")[0]
    function = contract.get_function_from_signature("f()")
    assert function is not None
    variables: list[Variable] = [*contract.state_variables, *function.local_variables]
    types: dict[str, FunctionType] = {}
    for variable in variables:
        assert isinstance(variable.type, FunctionType), variable
        types[str(variable.name)] = variable.type
    return types


def test_function_type_visibility(slither_from_solidity_source: SlitherFromSource) -> None:
    for version, legacy in (("0.4.24", True), ("0.4.24", False)):
        with slither_from_solidity_source(SOURCE, version, legacy=legacy) as slither:
            types = _types(slither)
            # From type names (state variables) and type strings (var declarations)
            visibilities = {name: t.visibility for name, t in types.items()}
            assert visibilities == {
                "ext": "external",
                "internalPointer": "internal",
                "defaultPointer": "internal",
                "a": "external",
                "b": "internal",
            }
            # An external function is an address and a selector, an internal one a code offset
            assert types["ext"].storage_size == (24, False)
            assert types["internalPointer"].storage_size == (8, False)
            assert types["ext"] != types["defaultPointer"]


TOP_LEVEL_ARRAYS = """
uint256 constant N = 2;
function f() pure returns (uint256) {
    uint256[N][3] memory a;
    return a[0][1];
}
"""


def test_nested_array_length_in_top_level_function(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    with slither_from_solidity_source(TOP_LEVEL_ARRAYS, "0.8.30") as slither:
        f = slither.compilation_units[0].functions_top_level[0]
        assert [str(v.type) for v in f.local_variables] == ["uint256[2][3]"]


def test_array_suffixes_of_type_strings() -> None:
    """The lengths of a type string, innermost first; not the number of brackets"""
    assert split_array_suffixes("uint8[3]") == ("uint8", [3])
    assert split_array_suffixes("uint8[2][]") == ("uint8", [2, None])
    assert split_array_suffixes("C.S[][4]") == ("C.S", [None, 4])
    assert split_array_suffixes("bytes32") == ("bytes32", [])


VAR_ARRAY = """
contract C {
    function f() public pure returns (uint8) {
        var a = [uint8(1), 2, 3];
        return a[2];
    }
}
"""


def test_var_array_takes_the_length_of_its_type(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """`var` takes the type solc prints, "uint8[3] memory", an array of 3 elements"""
    with slither_from_solidity_source(VAR_ARRAY, "0.4.24") as slither:
        f = slither.get_contract_from_name("C")[0].functions[0]
        assert [str(v.type) for v in f.local_variables] == ["uint8[3]"]
