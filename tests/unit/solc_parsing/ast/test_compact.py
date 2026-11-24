"""Conversion of solc's compact JSON AST into the typed AST."""

import pytest

from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.ast.compact import (
    convert_expression,
    convert_source_unit,
    convert_statement,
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


def _literal(value: str | None, hex_value: str = "01") -> JsonDict:
    return {
        "nodeType": "Literal",
        "src": "0:1:0",
        "id": 7,
        "kind": "number",
        "value": value,
        "hexValue": hex_value,
        "typeDescriptions": {"typeString": "int_const 1"},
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


def test_source_unit() -> None:
    unit = convert_source_unit(_source_unit(_contract()))
    assert unit.src == "0:100:3"
    assert unit.absolute_path == "a.sol"
    assert unit.exported_symbols == {"C": [10]}
    contract = unit.nodes[0]
    assert isinstance(contract, n.ContractDefinition)
    assert contract.name == "C"
    assert contract.contract_kind == "contract"
    assert not contract.abstract


def test_binary_operation_with_user_defined_operator() -> None:
    raw: JsonDict = {
        "nodeType": "BinaryOperation",
        "src": "0:5:0",
        "id": 3,
        "operator": "+",
        "function": 42,
        "commonType": {"typeIdentifier": "t_int256", "typeString": "int256"},
        "leftExpression": _identifier("a", 1),
        "rightExpression": _identifier("b", 2),
        "typeDescriptions": {"typeString": "Fixed"},
    }
    expression = convert_expression(raw)
    assert isinstance(expression, n.BinaryOperation)
    assert expression.function == 42
    assert expression.common_type == "int256"
    assert expression.type_string == "Fixed"
    assert isinstance(expression.left_expression, n.Identifier)
    assert expression.left_expression.referenced_declaration == 1


def test_tuple_keeps_omitted_components() -> None:
    raw: JsonDict = {
        "nodeType": "TupleExpression",
        "src": "0:5:0",
        "id": 3,
        "isInlineArray": False,
        "components": [_identifier("a", 1), None, _identifier("c", 2)],
        "typeDescriptions": {"typeString": "tuple(uint256,,uint256)"},
    }
    expression = convert_expression(raw)
    assert isinstance(expression, n.TupleExpression)
    assert [type(c) for c in expression.components] == [n.Identifier, type(None), n.Identifier]


def test_hex_literal_has_no_value() -> None:
    literal = convert_expression(_literal(None, "abcd"))
    assert isinstance(literal, n.Literal)
    assert literal.value is None
    assert literal.hex_value == "abcd"
    assert literal.kind == "number"


def test_elementary_type_name_expression_before_0_6() -> None:
    raw: JsonDict = {
        "nodeType": "ElementaryTypeNameExpression",
        "src": "0:4:0",
        "id": 3,
        "typeName": "uint8",
        "typeDescriptions": {"typeString": "type(uint8)"},
    }
    expression = convert_expression(raw)
    assert isinstance(expression, n.ElementaryTypeNameExpression)
    assert expression.type_name.name == "uint8"


def test_function_attributes_before_0_5() -> None:
    function = _only_function(_function(isConstructor=True, constant=True, payable=False))
    assert function.kind == "constructor"
    assert function.state_mutability == "view"
    assert function.visibility == "public"
    assert not function.virtual


def test_constant_function_before_0_4_16() -> None:
    # solc 0.4.12 to 0.4.15 flag constant functions with isDeclaredConst in the compact AST
    function = _only_function(_function(isConstructor=False, isDeclaredConst=True, payable=False))
    assert function.state_mutability == "view"


def test_function_attributes() -> None:
    raw = _function(
        kind="receive",
        stateMutability="payable",
        visibility="external",
        virtual=True,
        baseFunctions=[5],
        documentation={"nodeType": "StructuredDocumentation", "src": "0:1:0", "text": "doc"},
    )
    function = _only_function(raw)
    assert function.kind == "receive"
    assert function.state_mutability == "payable"
    assert function.visibility == "external"
    assert function.virtual
    assert function.base_functions == [5]
    assert function.documentation == "doc"


def test_import_without_alias() -> None:
    raw: JsonDict = {
        "nodeType": "ImportDirective",
        "src": "0:20:0",
        "id": 4,
        "absolutePath": "b.sol",
        "unitAlias": "",
        "symbolAliases": [
            {"foreign": _identifier("B", 3), "local": "A"},
            {"foreign": 3, "local": "D"},
        ],
    }
    unit = convert_source_unit(_source_unit(raw))
    directive = unit.nodes[0]
    assert isinstance(directive, n.ImportDirective)
    assert directive.unit_alias is None
    assert directive.symbol_aliases == [
        n.SymbolAlias(foreign="B", local="A"),
        n.SymbolAlias(foreign=None, local="D"),
    ]


def test_for_statement_without_parts() -> None:
    raw: JsonDict = {
        "nodeType": "ForStatement",
        "src": "0:12:0",
        "id": 3,
        "initializationExpression": None,
        "condition": None,
        "loopExpression": None,
        "body": {"nodeType": "Block", "src": "10:2:0", "id": 4, "statements": []},
    }
    statement = convert_statement(raw)
    assert isinstance(statement, n.ForStatement)
    assert statement.initialization_expression is None
    assert statement.condition is None
    assert statement.loop_expression is None
    assert isinstance(statement.body, n.Block)


def test_unknown_node_is_reported() -> None:
    with pytest.raises(ParsingError, match="WeirdStatement"):
        convert_statement({"nodeType": "WeirdStatement", "src": "0:1:0"})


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
