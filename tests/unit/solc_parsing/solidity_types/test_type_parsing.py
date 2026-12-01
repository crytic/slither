"""Solidity types parsed from type names and from the compiler's type strings."""

from slither.solc_parsing.solidity_types.type_parsing import split_array_suffixes


def test_array_suffixes_of_type_strings() -> None:
    """The lengths of a type string, innermost first; not the number of brackets"""
    assert split_array_suffixes("uint8[3]") == ("uint8", [3])
    assert split_array_suffixes("uint8[2][]") == ("uint8", [2, None])
    assert split_array_suffixes("C.S[][4]") == ("C.S", [None, 4])
    assert split_array_suffixes("bytes32") == ("bytes32", [])
