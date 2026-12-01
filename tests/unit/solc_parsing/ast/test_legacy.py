"""Conversion of solc's legacy JSON AST into the typed AST."""

from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.ast.legacy import (
    convert_expression,
    convert_source_unit,
    convert_statement,
)
from slither.solc_parsing.ast.nodes import JsonDict


def _identifier(name: str, src: str = "0:1:0") -> JsonDict:
    return {
        "name": "Identifier",
        "src": src,
        "id": 1,
        "attributes": {"value": name, "type": "uint256"},
    }


def _expression_statement(src: str) -> JsonDict:
    return {"name": "ExpressionStatement", "src": src, "id": 2, "children": [_identifier("i", src)]}


def _block(src: str) -> JsonDict:
    return {"name": "Block", "src": src, "id": 3, "children": []}


def _for(children: list[JsonDict], attributes: JsonDict | None = None) -> n.ForStatement:
    raw: JsonDict = {"name": "ForStatement", "src": "0:40:0", "id": 4, "children": children}
    if attributes is not None:
        raw["attributes"] = attributes
    statement = convert_statement(raw)
    assert isinstance(statement, n.ForStatement)
    return statement


def test_for_statement_expression_closest_to_for_is_the_initialization() -> None:
    # for (i = 0;;) {}
    statement = _for([_expression_statement("5:5:0"), _block("30:2:0")])
    assert isinstance(statement.initialization_expression, n.ExpressionStatement)
    assert statement.loop_expression is None


def _contract(attributes: JsonDict, children: list[JsonDict]) -> n.ContractDefinition:
    raw: JsonDict = {
        "name": "SourceUnit",
        "attributes": {"absolutePath": "a.sol", "exportedSymbols": {"L": [1]}},
        "children": [
            {
                "name": "ContractDefinition",
                "src": "0:50:0",
                "id": 1,
                "attributes": {
                    "name": "L",
                    "fullyImplemented": True,
                    "linearizedBaseContracts": [1],
                    **attributes,
                },
                "children": children,
            }
        ],
    }
    unit = convert_source_unit(raw)
    # Old solc versions do not report the location of the source unit
    assert unit.src is None
    contract = unit.nodes[0]
    assert isinstance(contract, n.ContractDefinition)
    return contract


def test_library_before_contract_kind() -> None:
    assert _contract({"isLibrary": True}, []).contract_kind == "library"
    assert _contract({"isLibrary": False}, []).contract_kind is None


def test_function_children_are_matched_by_kind() -> None:
    parameters: JsonDict = {"name": "ParameterList", "src": "5:2:0", "id": 3, "children": []}
    returns: JsonDict = {"name": "ParameterList", "src": "8:2:0", "id": 4, "children": []}
    documentation: JsonDict = {"name": "StructuredDocumentation", "attributes": {"text": "doc"}}
    function: JsonDict = {
        "name": "FunctionDefinition",
        "src": "0:20:0",
        "id": 5,
        "attributes": {"name": "f", "public": False, "constant": False, "payable": True},
        "children": [documentation, parameters, returns, _block("12:2:0")],
    }
    contract = _contract({}, [function])
    definition = contract.nodes[0]
    assert isinstance(definition, n.FunctionDefinition)
    assert definition.documentation == "doc"
    assert definition.parameters.src == "5:2:0"
    assert definition.return_parameters.src == "8:2:0"
    assert definition.body is not None
    assert definition.visibility == "private"
    assert definition.state_mutability == "payable"
    assert definition.kind == "function"


def _tuple(attributes: JsonDict, children: list[JsonDict] | None = None) -> n.TupleExpression:
    raw: JsonDict = {"name": "TupleExpression", "src": "0:9:0", "id": 5, "attributes": attributes}
    if children is not None:
        raw["children"] = children
    expression = convert_expression(raw)
    assert isinstance(expression, n.TupleExpression)
    return expression


def test_tuple_with_omitted_first_component_lists_it_in_the_attributes() -> None:
    # (, b) = f(): solc lists the components, holes included, in the attributes
    attributes: JsonDict = {"type": "tuple(,uint256)", "components": [None, _identifier("b")]}
    components = _tuple(attributes).components
    assert [type(c) for c in components] == [type(None), n.Identifier]


def test_tuple_omitted_component_after_a_nested_tuple() -> None:
    # ((a, b), , c) = ...
    nested: JsonDict = {
        "name": "TupleExpression",
        "src": "1:6:0",
        "id": 6,
        "attributes": {"type": "tuple(uint256,uint256)"},
        "children": [_identifier("a"), _identifier("b")],
    }
    attributes: JsonDict = {"type": "tuple(tuple(uint256,uint256),,uint256)"}
    components = _tuple(attributes, [nested, _identifier("c")]).components
    assert [type(c) for c in components] == [n.TupleExpression, type(None), n.Identifier]


def test_tuple_string_literal_with_commas_is_not_a_hole() -> None:
    literal: JsonDict = {
        "name": "Literal",
        "src": "1:6:0",
        "id": 7,
        "attributes": {"token": "string", "value": "a,,b", "type": 'literal_string "a,,b"'},
    }
    attributes: JsonDict = {"type": 'tuple(literal_string "a,,b",uint256)'}
    components = _tuple(attributes, [literal, _identifier("c")]).components
    assert [type(c) for c in components] == [n.Literal, n.Identifier]
