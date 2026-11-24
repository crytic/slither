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


def test_for_statement_uses_attribute_hints() -> None:
    statement = _for(
        [_identifier("c", "10:1:0"), _block("30:2:0")],
        {"initializationExpression": None, "loopExpression": None},
    )
    assert statement.initialization_expression is None
    assert isinstance(statement.condition, n.Identifier)
    assert statement.loop_expression is None


def test_for_statement_expression_closest_to_the_body_is_the_loop_expression() -> None:
    # for (;; i++) {}
    statement = _for([_expression_statement("8:3:0"), _block("13:2:0")])
    assert statement.initialization_expression is None
    assert isinstance(statement.loop_expression, n.ExpressionStatement)


def test_for_statement_expression_closest_to_for_is_the_initialization() -> None:
    # for (i = 0;;) {}
    statement = _for([_expression_statement("5:5:0"), _block("30:2:0")])
    assert isinstance(statement.initialization_expression, n.ExpressionStatement)
    assert statement.loop_expression is None


def test_tuple_omitted_components_are_recovered_from_the_type() -> None:
    raw: JsonDict = {
        "name": "TupleExpression",
        "src": "0:9:0",
        "id": 5,
        "attributes": {"type": "tuple(uint256,,uint256)"},
        "children": [_identifier("a"), _identifier("c")],
    }
    expression = convert_expression(raw)
    assert isinstance(expression, n.TupleExpression)
    assert [type(c) for c in expression.components] == [n.Identifier, type(None), n.Identifier]


def test_function_call_names() -> None:
    def call(names: list[object]) -> n.FunctionCall:
        raw: JsonDict = {
            "name": "FunctionCall",
            "src": "0:9:0",
            "id": 6,
            "attributes": {"type": "uint256", "type_conversion": False, "names": names},
            "children": [_identifier("f"), _identifier("a")],
        }
        expression = convert_expression(raw)
        assert isinstance(expression, n.FunctionCall)
        return expression

    assert call([None]).names == []
    named = call(["x"])
    assert named.names == ["x"]
    assert named.kind == "functionCall"
    assert isinstance(named.expression, n.Identifier)
    assert len(named.arguments) == 1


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


def test_inheritance_specifier_without_constructor_call() -> None:
    base: JsonDict = {
        "name": "UserDefinedTypeName",
        "src": "10:1:0",
        "id": 2,
        "attributes": {"name": "A", "referencedDeclaration": 9},
    }
    called: JsonDict = {"name": "InheritanceSpecifier", "src": "10:3:0", "children": [base]}
    not_called: JsonDict = {**called, "attributes": {"arguments": None}}
    contract = _contract({}, [called, not_called])
    first, second = contract.base_contracts
    assert first.arguments == []
    assert second.arguments is None
    assert first.base_name.referenced_declaration == 9
    # Old solc versions do not report the type of user defined type names
    assert isinstance(first.base_name, n.UserDefinedTypeName)
    assert first.base_name.type_string == "A"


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


def test_omitted_declarations_are_recovered_from_assignments() -> None:
    def declaration(name: str, node_id: int) -> JsonDict:
        return {
            "name": "VariableDeclaration",
            "src": "0:1:0",
            "id": node_id,
            "attributes": {"name": name, "type": "uint256", "storageLocation": "default"},
            "children": [
                {"name": "ElementaryTypeName", "src": "0:1:0", "attributes": {"name": "uint256"}}
            ],
        }

    raw: JsonDict = {
        "name": "VariableDeclarationStatement",
        "src": "0:30:0",
        "id": 9,
        "attributes": {"assignments": [1, None, 2]},
        "children": [declaration("a", 1), declaration("c", 2), _identifier("f")],
    }
    statement = convert_statement(raw)
    assert isinstance(statement, n.VariableDeclarationStatement)
    names = [None if d is None else d.name for d in statement.declarations]
    assert names == ["a", None, "c"]
    assert isinstance(statement.initial_value, n.Identifier)


def test_declaration_without_value_in_old_solc() -> None:
    # solc 0.4.x reports the assignments [null] for "uint a;"
    raw: JsonDict = {
        "name": "VariableDeclarationStatement",
        "src": "0:7:0",
        "id": 9,
        "attributes": {"assignments": [None], "initialValue": None},
        "children": [
            {
                "name": "VariableDeclaration",
                "src": "0:6:0",
                "id": 1,
                "attributes": {"name": "a", "type": "uint256"},
                "children": [
                    {
                        "name": "ElementaryTypeName",
                        "src": "0:4:0",
                        "attributes": {"name": "uint256"},
                    }
                ],
            }
        ],
    }
    statement = convert_statement(raw)
    assert isinstance(statement, n.VariableDeclarationStatement)
    assert [None if d is None else d.name for d in statement.declarations] == ["a"]
    assert statement.initial_value is None


def test_for_statement_parts_are_told_apart_by_kind_without_hints() -> None:
    # for (i = 0; ; i++) {} with solc 0.7, which does not report the null hints
    init = _expression_statement("5:5:0")
    loop = _expression_statement("13:3:0")
    statement = _for([init, loop, _block("18:2:0")])
    assert statement.initialization_expression is not None
    assert statement.initialization_expression.src == "5:5:0"
    assert statement.condition is None
    assert statement.loop_expression is not None
    assert statement.loop_expression.src == "13:3:0"


def test_for_statement_condition_followed_by_the_loop_expression() -> None:
    # for (; c; i++) {}
    statement = _for([_identifier("c", "6:1:0"), _expression_statement("9:3:0"), _block("14:2:0")])
    assert statement.initialization_expression is None
    assert isinstance(statement.condition, n.Identifier)
    assert isinstance(statement.loop_expression, n.ExpressionStatement)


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


def test_empty_tuple_in_old_solc() -> None:
    # solc 0.4 reports the components of "()" as [null]
    assert _tuple({"type": "tuple()", "components": [None]}).components == []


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


def _range(src: str, children: list[JsonDict]) -> n.IndexRangeAccess:
    raw: JsonDict = {"name": "IndexRangeAccess", "src": src, "id": 8, "children": children}
    expression = convert_expression(raw)
    assert isinstance(expression, n.IndexRangeAccess)
    return expression


def test_index_range_bound_without_hints_is_on_the_side_of_the_colon() -> None:
    # solc 0.7 does not report the null bound: "x[:4]" and "x[4:]"
    end_only = _range("65:5:0", [_identifier("x", "65:1:0"), _identifier("e", "68:1:0")])
    assert end_only.start_expression is None
    assert end_only.end_expression is not None
    start_only = _range("80:5:0", [_identifier("x", "80:1:0"), _identifier("s", "82:1:0")])
    assert start_only.start_expression is not None
    assert start_only.end_expression is None


def test_call_without_parentheses_in_solc_0_7() -> None:
    # solc 0.7 omits the null "arguments" of "is A" and of the modifier "m"
    base: JsonDict = {
        "name": "UserDefinedTypeName",
        "src": "10:1:0",
        "id": 2,
        "attributes": {"name": "A", "referencedDeclaration": 9},
    }
    specifier: JsonDict = {
        "name": "InheritanceSpecifier",
        "src": "10:1:0",
        "attributes": {},
        "children": [base],
    }
    assert _contract({}, [specifier]).base_contracts[0].arguments is None
    invocation: JsonDict = {
        "name": "ModifierInvocation",
        "src": "20:1:0",
        "id": 3,
        "attributes": {},
        "children": [_identifier("m", "20:1:0")],
    }
    parameters: JsonDict = {"name": "ParameterList", "src": "5:2:0", "id": 4, "children": []}
    function: JsonDict = {
        "name": "FunctionDefinition",
        "src": "0:30:0",
        "id": 5,
        "attributes": {"name": "f", "visibility": "public", "stateMutability": "nonpayable"},
        "children": [parameters, parameters, invocation, _block("25:2:0")],
    }
    definition = _contract({}, [function]).nodes[0]
    assert isinstance(definition, n.FunctionDefinition)
    assert definition.modifiers[0].arguments is None


def test_state_variable_with_override_specifier() -> None:
    # uint public override x;
    raw: JsonDict = {
        "name": "VariableDeclaration",
        "src": "0:25:0",
        "id": 1,
        "attributes": {"name": "x", "type": "uint256", "visibility": "public"},
        "children": [
            {"name": "ElementaryTypeName", "src": "0:4:0", "attributes": {"name": "uint256"}},
            {"name": "OverrideSpecifier", "src": "12:8:0", "id": 2, "attributes": {}},
        ],
    }
    variable = _contract({}, [raw]).nodes[0]
    assert isinstance(variable, n.VariableDeclaration)
    assert isinstance(variable.type_name, n.ElementaryTypeName)
    assert variable.value is None
