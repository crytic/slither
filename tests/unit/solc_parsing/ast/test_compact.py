"""Conversion of solc's compact JSON AST into the typed AST."""

import pytest

from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.ast.compact import (
    convert_expression,
    convert_source_unit,
)
from slither.solc_parsing.ast.nodes import JsonDict
from slither.solc_parsing.exceptions import ParsingError


def _identifier(name: str, ref: int, src: str = "0:1:0") -> JsonDict:
    return {
        "nodeType": "Identifier",
        "src": src,
        "id": ref + 100,
        "name": name,
        "referencedDeclaration": ref,
        "typeDescriptions": {"typeString": "uint256"},
    }


def _function(**extra: object) -> JsonDict:
    empty = {"nodeType": "ParameterList", "src": "0:0:0", "id": 1, "parameters": []}
    raw: JsonDict = {
        "nodeType": "FunctionDefinition",
        "src": "0:10:0",
        "id": 2,
        "name": "f",
        "parameters": empty,
        "returnParameters": empty,
        "modifiers": [],
        "body": None,
    }
    raw.update(extra)
    return raw


def _contract(*parts: JsonDict) -> JsonDict:
    return {
        "nodeType": "ContractDefinition",
        "src": "0:100:0",
        "id": 10,
        "name": "C",
        "contractKind": "contract",
        "fullyImplemented": True,
        "linearizedBaseContracts": [10],
        "baseContracts": [],
        "nodes": list(parts),
    }


def _source_unit(*parts: JsonDict) -> JsonDict:
    return {
        "nodeType": "SourceUnit",
        "src": "0:100:3",
        "id": 11,
        "absolutePath": "a.sol",
        "exportedSymbols": {"C": [10]},
        "nodes": list(parts),
    }


def _only_function(raw: JsonDict) -> n.FunctionDefinition:
    unit = convert_source_unit(_source_unit(_contract(raw)))
    contract = unit.nodes[0]
    assert isinstance(contract, n.ContractDefinition)
    function = contract.nodes[0]
    assert isinstance(function, n.FunctionDefinition)
    return function


def test_constant_function_before_0_4_16() -> None:
    # solc 0.4.12 to 0.4.15 flag constant functions with isDeclaredConst in the compact AST
    function = _only_function(_function(isConstructor=False, isDeclaredConst=True, payable=False))
    assert function.state_mutability == "view"


def test_wrong_field_type_is_reported() -> None:
    with pytest.raises(ParsingError, match="memberName should be a string"):
        convert_expression(
            {
                "nodeType": "MemberAccess",
                "src": "0:1:0",
                "expression": _identifier("a", 1),
                "memberName": 3,
            }
        )
