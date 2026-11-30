"""Helpers that read solc's AST fields and type strings."""

import pytest

from slither.solc_parsing.ast.fields import tuple_type_components


@pytest.mark.parametrize(
    ("type_string", "components"),
    [
        ("tuple()", []),
        ("tuple(uint256)", ["uint256"]),
        ("tuple(string memory,uint8)", ["string memory", "uint8"]),
        ("tuple(,uint256,)", ["", "uint256", ""]),
        ("tuple(tuple(uint256,bool),,uint256)", ["tuple(uint256,bool)", "", "uint256"]),
        (
            "tuple(function (uint256,bool) returns (uint256),bool)",
            ["function (uint256,bool) returns (uint256)", "bool"],
        ),
        ('tuple(literal_string "a,b",int_const 1)', ['literal_string "a,b"', "int_const 1"]),
        ('tuple(literal_string "(a,",uint256)', ['literal_string "(a,"', "uint256"]),
        ('tuple(literal_string ")",uint256)', ['literal_string ")"', "uint256"]),
    ],
)
def test_tuple_type_components(type_string: str, components: list[str]) -> None:
    assert tuple_type_components(type_string) == components
