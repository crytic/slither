"""
Conversion of solc's compact JSON AST (solc >= 0.4.12) into the typed AST of
slither.solc_parsing.ast.nodes.
"""

from collections.abc import Callable

from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.ast import yul_nodes as y
from slither.solc_parsing.ast.fields import (
    as_dict,
    describe,
    function_kind,
    function_visibility,
    get_bool,
    get_common_type,
    get_dict,
    get_dicts,
    get_external_references,
    get_documentation,
    get_exported_symbols,
    get_int,
    get_ints,
    get_optional_dicts,
    get_str,
    get_strs,
    get_unit_alias,
    is_json_dict,
    opt_bool,
    opt_dict,
    opt_int,
    opt_list,
    opt_str,
    state_mutability,
    variable_mutability,
)
from slither.solc_parsing.ast.nodes import JsonDict
from slither.solc_parsing.exceptions import ParsingError

# region Helpers


def _kind(raw: JsonDict) -> str:
    return get_str(raw, "nodeType")


def _type_string(raw: JsonDict) -> str | None:
    descriptions = opt_dict(raw, "typeDescriptions")
    if descriptions is None:
        return None
    return opt_str(descriptions, "typeString")


def _expressions(raw: JsonDict, key: str) -> list[n.Expression]:
    return [convert_expression(item) for item in get_dicts(raw, key)]


def _opt_expressions(raw: JsonDict, key: str) -> list[n.Expression] | None:
    items = opt_list(raw, key)
    if items is None:
        return None
    return [convert_expression(as_dict(item, describe(raw))) for item in items]


def _opt_expression(raw: JsonDict, key: str) -> n.Expression | None:
    value = opt_dict(raw, key)
    return None if value is None else convert_expression(value)


def _opt_statement(raw: JsonDict, key: str) -> n.Statement | None:
    value = opt_dict(raw, key)
    return None if value is None else convert_statement(value)


def _block(raw: JsonDict) -> n.Block:
    block = convert_statement(raw)
    if not isinstance(block, n.Block):
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} should be a Block")
    return block


def _opt_block(raw: JsonDict, key: str) -> n.Block | None:
    value = opt_dict(raw, key)
    return None if value is None else _block(value)


def _parameter_list(raw: JsonDict) -> n.ParameterList:
    return n.ParameterList(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        parameters=[_variable_declaration(item) for item in get_dicts(raw, "parameters")],
    )


def _opt_parameter_list(raw: JsonDict, key: str) -> n.ParameterList | None:
    value = opt_dict(raw, key)
    return None if value is None else _parameter_list(value)


def _identifier_path(raw: JsonDict) -> n.IdentifierPath:
    if _kind(raw) != "IdentifierPath":
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} should be an IdentifierPath")
    return n.IdentifierPath(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=get_str(raw, "name"),
        referenced_declaration=opt_int(raw, "referencedDeclaration"),
    )


def _user_type_or_path(raw: JsonDict) -> n.UserDefinedTypeName | n.IdentifierPath:
    if _kind(raw) == "IdentifierPath":
        return _identifier_path(raw)
    type_name = convert_type_name(raw)
    if not isinstance(type_name, n.UserDefinedTypeName):
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} should name a user type")
    return type_name


def _overrides(raw: JsonDict) -> list[n.UserDefinedTypeName | n.IdentifierPath]:
    specifier = opt_dict(raw, "overrides")
    if specifier is None:
        return []
    return [_user_type_or_path(item) for item in get_dicts(specifier, "overrides")]


# endregion
# region Expressions


def _assignment(raw: JsonDict) -> n.Assignment:
    return n.Assignment(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        operator=get_str(raw, "operator"),
        left_hand_side=convert_expression(get_dict(raw, "leftHandSide")),
        right_hand_side=convert_expression(get_dict(raw, "rightHandSide")),
    )


def _binary_operation(raw: JsonDict) -> n.BinaryOperation:
    return n.BinaryOperation(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        operator=get_str(raw, "operator"),
        left_expression=convert_expression(get_dict(raw, "leftExpression")),
        right_expression=convert_expression(get_dict(raw, "rightExpression")),
        common_type=get_common_type(raw),
        function=opt_int(raw, "function"),
    )


def _unary_operation(raw: JsonDict) -> n.UnaryOperation:
    return n.UnaryOperation(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        operator=get_str(raw, "operator"),
        prefix=get_bool(raw, "prefix"),
        sub_expression=convert_expression(get_dict(raw, "subExpression")),
        function=opt_int(raw, "function"),
    )


def _conditional(raw: JsonDict) -> n.Conditional:
    return n.Conditional(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        condition=convert_expression(get_dict(raw, "condition")),
        true_expression=convert_expression(get_dict(raw, "trueExpression")),
        false_expression=convert_expression(get_dict(raw, "falseExpression")),
    )


def _tuple_expression(raw: JsonDict) -> n.TupleExpression:
    components = get_optional_dicts(raw, "components")
    return n.TupleExpression(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        components=[None if c is None else convert_expression(c) for c in components],
        is_inline_array=opt_bool(raw, "isInlineArray") or False,
    )


def _function_call(raw: JsonDict) -> n.FunctionCall:
    return n.FunctionCall(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        kind=get_str(raw, "kind"),
        expression=convert_expression(get_dict(raw, "expression")),
        arguments=_expressions(raw, "arguments"),
        names=get_strs(raw, "names") if raw.get("names") else [],
    )


def _function_call_options(raw: JsonDict) -> n.FunctionCallOptions:
    return n.FunctionCallOptions(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        expression=convert_expression(get_dict(raw, "expression")),
        names=get_strs(raw, "names"),
        options=_expressions(raw, "options"),
    )


def _new_expression(raw: JsonDict) -> n.NewExpression:
    return n.NewExpression(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        type_name=convert_type_name(get_dict(raw, "typeName")),
    )


def _member_access(raw: JsonDict) -> n.MemberAccess:
    return n.MemberAccess(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        expression=convert_expression(get_dict(raw, "expression")),
        member_name=get_str(raw, "memberName"),
        referenced_declaration=opt_int(raw, "referencedDeclaration"),
    )


def _index_access(raw: JsonDict) -> n.IndexAccess:
    return n.IndexAccess(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        base_expression=convert_expression(get_dict(raw, "baseExpression")),
        index_expression=_opt_expression(raw, "indexExpression"),
    )


def _index_range_access(raw: JsonDict) -> n.IndexRangeAccess:
    return n.IndexRangeAccess(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        base_expression=convert_expression(get_dict(raw, "baseExpression")),
        start_expression=_opt_expression(raw, "startExpression"),
        end_expression=_opt_expression(raw, "endExpression"),
    )


def _identifier(raw: JsonDict) -> n.Identifier:
    return n.Identifier(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        name=get_str(raw, "name"),
        referenced_declaration=opt_int(raw, "referencedDeclaration"),
    )


def _elementary_type_name_expression(raw: JsonDict) -> n.ElementaryTypeNameExpression:
    src = get_str(raw, "src")
    type_name = raw.get("typeName")
    if isinstance(type_name, str):
        # Before solc 0.6.0, typeName is the name of the type
        elementary = n.ElementaryTypeName(src=src, name=type_name)
    else:
        elementary = _elementary_type_name(get_dict(raw, "typeName"))
    return n.ElementaryTypeNameExpression(
        src=src, id=opt_int(raw, "id"), type_string=_type_string(raw), type_name=elementary
    )


def _literal(raw: JsonDict) -> n.Literal:
    return n.Literal(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        kind=opt_str(raw, "kind"),
        value=opt_str(raw, "value"),
        hex_value=opt_str(raw, "hexValue"),
        subdenomination=opt_str(raw, "subdenomination"),
    )


_EXPRESSIONS: dict[str, Callable[[JsonDict], n.Expression]] = {
    "Assignment": _assignment,
    "BinaryOperation": _binary_operation,
    "UnaryOperation": _unary_operation,
    "Conditional": _conditional,
    "TupleExpression": _tuple_expression,
    "FunctionCall": _function_call,
    "FunctionCallOptions": _function_call_options,
    "NewExpression": _new_expression,
    "MemberAccess": _member_access,
    "IndexAccess": _index_access,
    "IndexRangeAccess": _index_range_access,
    "Identifier": _identifier,
    "ElementaryTypeNameExpression": _elementary_type_name_expression,
    "Literal": _literal,
}


def convert_expression(raw: JsonDict) -> n.Expression:
    converter = _EXPRESSIONS.get(_kind(raw))
    if converter is None:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} is not an expression")
    return converter(raw)


# endregion
# region Type names


def _elementary_type_name(raw: JsonDict) -> n.ElementaryTypeName:
    return n.ElementaryTypeName(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=get_str(raw, "name"),
        state_mutability=opt_str(raw, "stateMutability"),
    )


def _user_defined_type_name(raw: JsonDict) -> n.UserDefinedTypeName:
    name = opt_str(raw, "name")
    path = opt_dict(raw, "pathNode")
    if name is None and path is not None:
        # Since solc 0.8.0 the name is only available in the path node
        name = _identifier_path(path).name
    type_string = _type_string(raw)
    if type_string is None:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} has no type description")
    return n.UserDefinedTypeName(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=name,
        type_string=type_string,
        referenced_declaration=opt_int(raw, "referencedDeclaration"),
    )


def _function_type_name(raw: JsonDict) -> n.FunctionTypeName:
    return n.FunctionTypeName(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        parameter_types=_parameter_list(get_dict(raw, "parameterTypes")),
        return_parameter_types=_parameter_list(get_dict(raw, "returnParameterTypes")),
        visibility=opt_str(raw, "visibility"),
        state_mutability=state_mutability(raw),
    )


def _mapping(raw: JsonDict) -> n.Mapping:
    return n.Mapping(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        key_type=convert_type_name(get_dict(raw, "keyType")),
        value_type=convert_type_name(get_dict(raw, "valueType")),
    )


def _array_type_name(raw: JsonDict) -> n.ArrayTypeName:
    return n.ArrayTypeName(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        base_type=convert_type_name(get_dict(raw, "baseType")),
        length=_opt_expression(raw, "length"),
    )


_TYPE_NAMES: dict[str, Callable[[JsonDict], n.TypeName]] = {
    "ElementaryTypeName": _elementary_type_name,
    "UserDefinedTypeName": _user_defined_type_name,
    "FunctionTypeName": _function_type_name,
    "Mapping": _mapping,
    "ArrayTypeName": _array_type_name,
}


def convert_type_name(raw: JsonDict) -> n.TypeName:
    converter = _TYPE_NAMES.get(_kind(raw))
    if converter is None:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} is not a type name")
    return converter(raw)


# endregion
# region Statements


def _block_statement(raw: JsonDict) -> n.Block:
    statements = [convert_statement(item) for item in get_dicts(raw, "statements")]
    return n.Block(src=get_str(raw, "src"), id=opt_int(raw, "id"), statements=statements)


def _unchecked_block(raw: JsonDict) -> n.UncheckedBlock:
    statements = [convert_statement(item) for item in get_dicts(raw, "statements")]
    return n.UncheckedBlock(src=get_str(raw, "src"), id=opt_int(raw, "id"), statements=statements)


def _placeholder(raw: JsonDict) -> n.PlaceholderStatement:
    return n.PlaceholderStatement(src=get_str(raw, "src"), id=opt_int(raw, "id"))


def _if_statement(raw: JsonDict) -> n.IfStatement:
    return n.IfStatement(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        condition=convert_expression(get_dict(raw, "condition")),
        true_body=convert_statement(get_dict(raw, "trueBody")),
        false_body=_opt_statement(raw, "falseBody"),
    )


def _while_statement(raw: JsonDict) -> n.WhileStatement:
    return n.WhileStatement(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        condition=convert_expression(get_dict(raw, "condition")),
        body=convert_statement(get_dict(raw, "body")),
    )


def _do_while_statement(raw: JsonDict) -> n.DoWhileStatement:
    return n.DoWhileStatement(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        condition=convert_expression(get_dict(raw, "condition")),
        body=convert_statement(get_dict(raw, "body")),
    )


def _for_statement(raw: JsonDict) -> n.ForStatement:
    return n.ForStatement(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        initialization_expression=_opt_statement(raw, "initializationExpression"),
        condition=_opt_expression(raw, "condition"),
        loop_expression=_opt_statement(raw, "loopExpression"),
        body=convert_statement(get_dict(raw, "body")),
    )


def _continue(raw: JsonDict) -> n.Continue:
    return n.Continue(src=get_str(raw, "src"), id=opt_int(raw, "id"))


def _break(raw: JsonDict) -> n.Break:
    return n.Break(src=get_str(raw, "src"), id=opt_int(raw, "id"))


def _return(raw: JsonDict) -> n.Return:
    return n.Return(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        expression=_opt_expression(raw, "expression"),
    )


def _throw(raw: JsonDict) -> n.Throw:
    return n.Throw(src=get_str(raw, "src"), id=opt_int(raw, "id"))


def _emit_statement(raw: JsonDict) -> n.EmitStatement:
    return n.EmitStatement(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        event_call=convert_expression(get_dict(raw, "eventCall")),
    )


def _revert_statement(raw: JsonDict) -> n.RevertStatement:
    return n.RevertStatement(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        error_call=convert_expression(get_dict(raw, "errorCall")),
    )


def _variable_declaration_statement(raw: JsonDict) -> n.VariableDeclarationStatement:
    declarations = get_optional_dicts(raw, "declarations")
    return n.VariableDeclarationStatement(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        declarations=[None if d is None else _variable_declaration(d) for d in declarations],
        initial_value=_opt_expression(raw, "initialValue"),
    )


def _expression_statement(raw: JsonDict) -> n.ExpressionStatement:
    return n.ExpressionStatement(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        expression=convert_expression(get_dict(raw, "expression")),
    )


def _try_catch_clause(raw: JsonDict) -> n.TryCatchClause:
    return n.TryCatchClause(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        error_name=opt_str(raw, "errorName") or "",
        parameters=_opt_parameter_list(raw, "parameters"),
        block=_block(get_dict(raw, "block")),
    )


def _try_statement(raw: JsonDict) -> n.TryStatement:
    return n.TryStatement(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        external_call=convert_expression(get_dict(raw, "externalCall")),
        clauses=[_try_catch_clause(item) for item in get_dicts(raw, "clauses")],
    )


# region Yul


def _yul_identifier(raw: JsonDict) -> y.YulIdentifier:
    return y.YulIdentifier(src=get_str(raw, "src"), name=get_str(raw, "name"))


def _yul_literal(raw: JsonDict) -> y.YulLiteral:
    return y.YulLiteral(
        src=get_str(raw, "src"),
        kind=opt_str(raw, "kind") or "",
        value=opt_str(raw, "value"),
        hex_value=opt_str(raw, "hexValue"),
    )


def _yul_function_call(raw: JsonDict) -> y.YulFunctionCall:
    return y.YulFunctionCall(
        src=get_str(raw, "src"),
        function_name=_yul_identifier(get_dict(raw, "functionName")),
        arguments=[convert_yul_expression(a) for a in get_dicts(raw, "arguments")],
    )


_YUL_EXPRESSIONS: dict[str, Callable[[JsonDict], y.YulExpression]] = {
    "YulIdentifier": _yul_identifier,
    "YulLiteral": _yul_literal,
    "YulFunctionCall": _yul_function_call,
}


def convert_yul_expression(raw: JsonDict) -> y.YulExpression:
    converter = _YUL_EXPRESSIONS.get(_kind(raw))
    if converter is None:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} is not a Yul expression")
    return converter(raw)


def _yul_typed_names(raw: JsonDict, key: str) -> list[y.YulTypedName]:
    return [
        y.YulTypedName(src=get_str(t, "src"), name=get_str(t, "name"))
        for t in (get_dicts(raw, key) if key in raw and raw[key] is not None else [])
    ]


def convert_yul_block(raw: JsonDict) -> y.YulBlock:
    return y.YulBlock(
        src=get_str(raw, "src"),
        statements=[_yul_statement(s) for s in get_dicts(raw, "statements")],
    )


def _yul_variable_declaration(raw: JsonDict) -> y.YulVariableDeclaration:
    value = opt_dict(raw, "value")
    return y.YulVariableDeclaration(
        src=get_str(raw, "src"),
        variables=_yul_typed_names(raw, "variables"),
        value=None if value is None else convert_yul_expression(value),
    )


def _yul_assignment(raw: JsonDict) -> y.YulAssignment:
    return y.YulAssignment(
        src=get_str(raw, "src"),
        variable_names=[_yul_identifier(v) for v in get_dicts(raw, "variableNames")],
        value=convert_yul_expression(get_dict(raw, "value")),
    )


def _yul_expression_statement(raw: JsonDict) -> y.YulExpressionStatement:
    return y.YulExpressionStatement(
        src=get_str(raw, "src"), expression=convert_yul_expression(get_dict(raw, "expression"))
    )


def _yul_if(raw: JsonDict) -> y.YulIf:
    return y.YulIf(
        src=get_str(raw, "src"),
        condition=convert_yul_expression(get_dict(raw, "condition")),
        body=convert_yul_block(get_dict(raw, "body")),
    )


def _yul_case(raw: JsonDict) -> y.YulCase:
    value = raw.get("value")
    # solc gives the default case the value "default"
    return y.YulCase(
        src=get_str(raw, "src"),
        value=_yul_literal(as_dict(value, describe(raw))) if value != "default" else None,
        body=convert_yul_block(get_dict(raw, "body")),
    )


def _yul_switch(raw: JsonDict) -> y.YulSwitch:
    return y.YulSwitch(
        src=get_str(raw, "src"),
        expression=convert_yul_expression(get_dict(raw, "expression")),
        cases=[_yul_case(c) for c in get_dicts(raw, "cases")],
    )


def _yul_for_loop(raw: JsonDict) -> y.YulForLoop:
    return y.YulForLoop(
        src=get_str(raw, "src"),
        pre=convert_yul_block(get_dict(raw, "pre")),
        condition=convert_yul_expression(get_dict(raw, "condition")),
        post=convert_yul_block(get_dict(raw, "post")),
        body=convert_yul_block(get_dict(raw, "body")),
    )


def _yul_function_definition(raw: JsonDict) -> y.YulFunctionDefinition:
    return y.YulFunctionDefinition(
        src=get_str(raw, "src"),
        name=get_str(raw, "name"),
        parameters=_yul_typed_names(raw, "parameters"),
        return_variables=_yul_typed_names(raw, "returnVariables"),
        body=convert_yul_block(get_dict(raw, "body")),
    )


_YUL_STATEMENTS: dict[str, Callable[[JsonDict], y.YulStatement]] = {
    "YulBlock": convert_yul_block,
    "YulVariableDeclaration": _yul_variable_declaration,
    "YulAssignment": _yul_assignment,
    "YulExpressionStatement": _yul_expression_statement,
    "YulIf": _yul_if,
    "YulSwitch": _yul_switch,
    "YulForLoop": _yul_for_loop,
    "YulFunctionDefinition": _yul_function_definition,
    "YulBreak": lambda raw: y.YulBreak(src=get_str(raw, "src")),
    "YulContinue": lambda raw: y.YulContinue(src=get_str(raw, "src")),
    "YulLeave": lambda raw: y.YulLeave(src=get_str(raw, "src")),
}


def _yul_statement(raw: JsonDict) -> y.YulStatement:
    converter = _YUL_STATEMENTS.get(_kind(raw))
    if converter is None:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} is not a Yul statement")
    return converter(raw)


# endregion


def _inline_assembly(raw: JsonDict) -> n.InlineAssembly:
    yul = opt_dict(raw, "AST")
    return n.InlineAssembly(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        yul=None if yul is None else convert_yul_block(yul),
        operations=opt_str(raw, "operations"),
        external_references=get_external_references(raw),
    )


_STATEMENTS: dict[str, Callable[[JsonDict], n.Statement]] = {
    "Block": _block_statement,
    "UncheckedBlock": _unchecked_block,
    "PlaceholderStatement": _placeholder,
    "IfStatement": _if_statement,
    "WhileStatement": _while_statement,
    "DoWhileStatement": _do_while_statement,
    "ForStatement": _for_statement,
    "Continue": _continue,
    "Break": _break,
    "Return": _return,
    "Throw": _throw,
    "EmitStatement": _emit_statement,
    "RevertStatement": _revert_statement,
    "VariableDeclarationStatement": _variable_declaration_statement,
    "ExpressionStatement": _expression_statement,
    "TryStatement": _try_statement,
    "InlineAssembly": _inline_assembly,
}


def convert_statement(raw: JsonDict) -> n.Statement:
    converter = _STATEMENTS.get(_kind(raw))
    if converter is None:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} is not a statement")
    return converter(raw)


# endregion
# region Declarations


def _variable_declaration(raw: JsonDict) -> n.VariableDeclaration:
    type_name = opt_dict(raw, "typeName")
    return n.VariableDeclaration(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=get_str(raw, "name"),
        type_name=None if type_name is None else convert_type_name(type_name),
        value=_opt_expression(raw, "value"),
        type_string=_type_string(raw),
        mutability=variable_mutability(raw),
        visibility=opt_str(raw, "visibility") or "internal",
        storage_location=opt_str(raw, "storageLocation"),
        indexed=opt_bool(raw, "indexed"),
        documentation=get_documentation(raw),
    )


def _modifier_invocation(raw: JsonDict) -> n.ModifierInvocation:
    name = get_dict(raw, "modifierName")
    modifier_name = _identifier_path(name) if _kind(name) == "IdentifierPath" else _identifier(name)
    return n.ModifierInvocation(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        modifier_name=modifier_name,
        arguments=_opt_expressions(raw, "arguments"),
    )


def _function_definition(raw: JsonDict) -> n.FunctionDefinition:
    name = get_str(raw, "name")
    return n.FunctionDefinition(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=name,
        kind=function_kind(raw, name),
        state_mutability=state_mutability(raw),
        visibility=function_visibility(raw),
        virtual=opt_bool(raw, "virtual") or False,
        parameters=_parameter_list(get_dict(raw, "parameters")),
        return_parameters=_parameter_list(get_dict(raw, "returnParameters")),
        modifiers=[_modifier_invocation(item) for item in get_dicts(raw, "modifiers")],
        body=_opt_block(raw, "body"),
        base_functions=get_ints(raw, "baseFunctions") if "baseFunctions" in raw else [],
        overrides=_overrides(raw),
        documentation=get_documentation(raw),
    )


def _modifier_definition(raw: JsonDict) -> n.ModifierDefinition:
    return n.ModifierDefinition(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=get_str(raw, "name"),
        visibility=function_visibility(raw),
        virtual=opt_bool(raw, "virtual") or False,
        parameters=_parameter_list(get_dict(raw, "parameters")),
        body=_opt_block(raw, "body"),
        overrides=_overrides(raw),
        documentation=get_documentation(raw),
    )


def _event_definition(raw: JsonDict) -> n.EventDefinition:
    return n.EventDefinition(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=get_str(raw, "name"),
        parameters=_parameter_list(get_dict(raw, "parameters")),
        anonymous=opt_bool(raw, "anonymous") or False,
        documentation=get_documentation(raw),
    )


def _error_definition(raw: JsonDict) -> n.ErrorDefinition:
    return n.ErrorDefinition(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=get_str(raw, "name"),
        parameters=_parameter_list(get_dict(raw, "parameters")),
        documentation=get_documentation(raw),
    )


def _struct_definition(raw: JsonDict) -> n.StructDefinition:
    return n.StructDefinition(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=get_str(raw, "name"),
        canonical_name=opt_str(raw, "canonicalName"),
        members=[_variable_declaration(item) for item in get_dicts(raw, "members")],
    )


def _enum_value(raw: JsonDict) -> n.EnumValue:
    return n.EnumValue(src=get_str(raw, "src"), id=opt_int(raw, "id"), name=get_str(raw, "name"))


def _enum_definition(raw: JsonDict) -> n.EnumDefinition:
    return n.EnumDefinition(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=get_str(raw, "name"),
        canonical_name=opt_str(raw, "canonicalName"),
        members=[_enum_value(item) for item in get_dicts(raw, "members")],
    )


def _user_defined_value_type(raw: JsonDict) -> n.UserDefinedValueTypeDefinition:
    underlying = get_dict(raw, "underlyingType")
    if _kind(underlying) != "ElementaryTypeName":
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} has a non elementary type")
    return n.UserDefinedValueTypeDefinition(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        name=get_str(raw, "name"),
        underlying_type=_elementary_type_name(underlying),
    )


def _using_for_function(raw: JsonDict) -> n.UsingForFunction:
    function = opt_dict(raw, "function")
    definition = opt_dict(raw, "definition")
    return n.UsingForFunction(
        function=None if function is None else _identifier_path(function),
        definition=None if definition is None else _identifier_path(definition),
        operator=opt_str(raw, "operator"),
    )


def _using_for_directive(raw: JsonDict) -> n.UsingForDirective:
    library = opt_dict(raw, "libraryName")
    type_name = opt_dict(raw, "typeName")
    function_list = get_dicts(raw, "functionList") if raw.get("functionList") else []
    return n.UsingForDirective(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        library_name=None if library is None else _user_type_or_path(library),
        function_list=[_using_for_function(item) for item in function_list],
        type_name=None if type_name is None else convert_type_name(type_name),
        is_global=opt_bool(raw, "global") or False,
    )


def _inheritance_specifier(raw: JsonDict) -> n.InheritanceSpecifier:
    return n.InheritanceSpecifier(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        base_name=_user_type_or_path(get_dict(raw, "baseName")),
        arguments=_opt_expressions(raw, "arguments"),
    )


_CONTRACT_PARTS: dict[str, Callable[[JsonDict], n.ContractPart]] = {
    "FunctionDefinition": _function_definition,
    "ModifierDefinition": _modifier_definition,
    "EventDefinition": _event_definition,
    "ErrorDefinition": _error_definition,
    "VariableDeclaration": _variable_declaration,
    "StructDefinition": _struct_definition,
    "EnumDefinition": _enum_definition,
    "UsingForDirective": _using_for_directive,
    "UserDefinedValueTypeDefinition": _user_defined_value_type,
}


def _contract_part(raw: JsonDict) -> n.ContractPart:
    converter = _CONTRACT_PARTS.get(_kind(raw))
    if converter is None:
        raise ParsingError(f"Unexpected solc AST: unknown contract item {describe(raw)}")
    return converter(raw)


def _storage_layout_base_slot(raw: JsonDict) -> n.Expression | None:
    layout = opt_dict(raw, "storageLayout")
    if layout is None:
        return None
    return convert_expression(get_dict(layout, "baseSlotExpression"))


def _contract_definition(raw: JsonDict) -> n.ContractDefinition:
    return n.ContractDefinition(
        src=get_str(raw, "src"),
        id=get_int(raw, "id"),
        name=get_str(raw, "name"),
        contract_kind=opt_str(raw, "contractKind"),
        abstract=opt_bool(raw, "abstract") or False,
        fully_implemented=get_bool(raw, "fullyImplemented"),
        linearized_base_contracts=get_ints(raw, "linearizedBaseContracts"),
        base_contracts=[_inheritance_specifier(b) for b in get_dicts(raw, "baseContracts")],
        nodes=[_contract_part(item) for item in get_dicts(raw, "nodes")],
        storage_layout_base_slot=_storage_layout_base_slot(raw),
        documentation=get_documentation(raw),
    )


def _pragma_directive(raw: JsonDict) -> n.PragmaDirective:
    return n.PragmaDirective(
        src=get_str(raw, "src"), id=opt_int(raw, "id"), literals=get_strs(raw, "literals")
    )


def _symbol_alias(raw: JsonDict) -> n.SymbolAlias:
    foreign = raw.get("foreign")
    foreign_name = None
    if is_json_dict(foreign) and "name" in foreign:
        foreign_name = get_str(foreign, "name")
    return n.SymbolAlias(foreign=foreign_name, local=opt_str(raw, "local"))


def _import_directive(raw: JsonDict) -> n.ImportDirective:
    aliases = get_dicts(raw, "symbolAliases") if raw.get("symbolAliases") else []
    return n.ImportDirective(
        src=get_str(raw, "src"),
        id=opt_int(raw, "id"),
        absolute_path=get_str(raw, "absolutePath"),
        unit_alias=get_unit_alias(raw),
        symbol_aliases=[_symbol_alias(alias) for alias in aliases],
    )


_SOURCE_UNIT_PARTS: dict[str, Callable[[JsonDict], n.SourceUnitPart]] = {
    "FunctionDefinition": _function_definition,
    "EventDefinition": _event_definition,
    "ErrorDefinition": _error_definition,
    "VariableDeclaration": _variable_declaration,
    "StructDefinition": _struct_definition,
    "EnumDefinition": _enum_definition,
    "UsingForDirective": _using_for_directive,
    "UserDefinedValueTypeDefinition": _user_defined_value_type,
    "PragmaDirective": _pragma_directive,
    "ImportDirective": _import_directive,
    "ContractDefinition": _contract_definition,
}


def _source_unit_part(raw: JsonDict) -> n.SourceUnitPart:
    converter = _SOURCE_UNIT_PARTS.get(_kind(raw))
    if converter is None:
        raise ParsingError(f"Top level {_kind(raw)} not supported")
    return converter(raw)


def convert_source_unit(raw: JsonDict) -> n.SourceUnit:
    if _kind(raw) != "SourceUnit":
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} should be a SourceUnit")
    return n.SourceUnit(
        src=opt_str(raw, "src"),
        id=opt_int(raw, "id"),
        absolute_path=opt_str(raw, "absolutePath"),
        exported_symbols=get_exported_symbols(raw),
        nodes=[_source_unit_part(item) for item in get_dicts(raw, "nodes")],
    )


# endregion
