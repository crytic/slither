"""
Conversion of solc's legacy JSON AST into the typed AST of slither.solc_parsing.ast.nodes.

The legacy format is the only one available before solc 0.4.12, and can be requested up to
solc 0.7.x. Each node has a "name" (its kind), an optional "attributes" object and an optional
"children" list. Children are positional and omitted when absent, so some of them can only be told
apart by their kind or by hints in the attributes.
"""

from collections.abc import Callable

from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.ast.fields import (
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
    get_ints,
    get_optional_dicts,
    get_str,
    get_strs,
    get_unit_alias,
    opt_bool,
    opt_int,
    opt_list,
    opt_str,
    state_mutability,
    unexpected,
    variable_mutability,
)
from slither.solc_parsing.ast.nodes import JsonDict
from slither.solc_parsing.exceptions import ParsingError

_TYPE_NAME_KINDS = {
    "ElementaryTypeName",
    "UserDefinedTypeName",
    "FunctionTypeName",
    "Mapping",
    "ArrayTypeName",
}

# region Helpers


def _kind(raw: JsonDict) -> str:
    return get_str(raw, "name")


def _attributes(raw: JsonDict) -> JsonDict:
    if raw.get("attributes") is None:
        return {}
    return get_dict(raw, "attributes")


def _children(raw: JsonDict) -> list[JsonDict]:
    if raw.get("children") is None:
        return []
    return get_dicts(raw, "children")


def _children_of_kind(raw: JsonDict, kind: str) -> list[JsonDict]:
    return [child for child in _children(raw) if _kind(child) == kind]


def _child(raw: JsonDict, index: int) -> JsonDict:
    children = _children(raw)
    if index >= len(children):
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} has no child {index}")
    return children[index]


def _opt_child(raw: JsonDict, index: int) -> JsonDict | None:
    children = _children(raw)
    return children[index] if index < len(children) else None


def _src(raw: JsonDict) -> str:
    return get_str(raw, "src")


def _src_range(raw: JsonDict) -> tuple[int, int]:
    """Start and end offsets of a node, from its "start:length:file" source location."""
    start, length = _src(raw).split(":")[:2]
    return int(start), int(start) + int(length)


def _is_null_hint(attributes: JsonDict, key: str) -> bool:
    """solc < 0.7 reports an absent child with a null attribute; solc 0.7 omits it."""
    return key in attributes and attributes[key] is None


def _type_string(raw: JsonDict) -> str | None:
    return opt_str(_attributes(raw), "type")


def _opt_expression(raw: JsonDict | None) -> n.Expression | None:
    return None if raw is None else convert_expression(raw)


def _opt_statement(raw: JsonDict | None) -> n.Statement | None:
    return None if raw is None else convert_statement(raw)


def _block(raw: JsonDict) -> n.Block:
    block = convert_statement(raw)
    if not isinstance(block, n.Block):
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} should be a Block")
    return block


def _documentation(raw: JsonDict) -> str | None:
    """A StructuredDocumentation child replaces the documentation attribute in solc 0.6.x."""
    for child in _children_of_kind(raw, "StructuredDocumentation"):
        return get_str(_attributes(child), "text")
    return get_documentation(_attributes(raw))


def _parameter_list(raw: JsonDict) -> n.ParameterList:
    if _kind(raw) != "ParameterList":
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} should be a ParameterList")
    return n.ParameterList(
        src=_src(raw),
        id=opt_int(raw, "id"),
        parameters=[_variable_declaration(child) for child in _children(raw)],
    )


def _parameter_lists(raw: JsonDict) -> list[n.ParameterList]:
    return [_parameter_list(child) for child in _children_of_kind(raw, "ParameterList")]


def _user_type_or_path(raw: JsonDict) -> n.UserDefinedTypeName | n.IdentifierPath:
    type_name = convert_type_name(raw)
    if not isinstance(type_name, n.UserDefinedTypeName):
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} should name a user type")
    return type_name


def _overrides(raw: JsonDict) -> list[n.UserDefinedTypeName | n.IdentifierPath]:
    return [
        _user_type_or_path(type_name)
        for specifier in _children_of_kind(raw, "OverrideSpecifier")
        for type_name in _children(specifier)
    ]


# endregion
# region Expressions


def _assignment(raw: JsonDict) -> n.Assignment:
    return n.Assignment(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        operator=get_str(_attributes(raw), "operator"),
        left_hand_side=convert_expression(_child(raw, 0)),
        right_hand_side=convert_expression(_child(raw, 1)),
    )


def _binary_operation(raw: JsonDict) -> n.BinaryOperation:
    attributes = _attributes(raw)
    return n.BinaryOperation(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        operator=get_str(attributes, "operator"),
        left_expression=convert_expression(_child(raw, 0)),
        right_expression=convert_expression(_child(raw, 1)),
        common_type=get_common_type(attributes),
        function=opt_int(attributes, "function"),
    )


def _unary_operation(raw: JsonDict) -> n.UnaryOperation:
    attributes = _attributes(raw)
    return n.UnaryOperation(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        operator=get_str(attributes, "operator"),
        prefix=get_bool(attributes, "prefix"),
        sub_expression=convert_expression(_child(raw, 0)),
        function=opt_int(attributes, "function"),
    )


def _conditional(raw: JsonDict) -> n.Conditional:
    return n.Conditional(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        condition=convert_expression(_child(raw, 0)),
        true_expression=convert_expression(_child(raw, 1)),
        false_expression=convert_expression(_child(raw, 2)),
    )


def _tuple_type_elements(type_string: str) -> list[str]:
    """
    The element types of "tuple(T1,T2,...)", where an element can be a tuple itself or a string
    literal type with commas, as in 'literal_string "a,b"'.
    """
    elements: list[str] = []
    depth, quoted, start = 0, False, len("tuple(")
    for index in range(start, len(type_string) - 1):
        char = type_string[index]
        if char == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            elements.append(type_string[start:index])
            start = index + 1
    elements.append(type_string[start:-1])
    return elements


def _with_omitted_components(
    raw: JsonDict, expressions: list[n.Expression]
) -> list[n.Expression | None]:
    """
    Omitted components, as in "(a, , c) = f()", are not in the children but are the empty
    elements of the tuple type: "tuple(uint256,,uint256)".
    """
    type_string = _type_string(raw) or ""
    if not type_string.startswith("tuple(") or type_string == "tuple()":
        return list(expressions)
    elements = _tuple_type_elements(type_string)
    if "" not in elements:
        return list(expressions)
    if len(elements) - elements.count("") != len(expressions):
        raise unexpected(_attributes(raw), "type", f"a tuple of {len(expressions)} components")
    remaining = iter(expressions)
    return [None if element == "" else next(remaining) for element in elements]


def _tuple_components(raw: JsonDict) -> list[n.Expression | None]:
    if "children" in raw:
        return _with_omitted_components(raw, [convert_expression(c) for c in _children(raw)])
    # solc lists the components in the attributes, omitted ones included, when the first one is
    # omitted, as in "(, b) = f()". It reports the empty tuple "()" with the components [null].
    components = get_optional_dicts(_attributes(raw), "components")
    if components == [None]:
        return []
    return [_opt_expression(component) for component in components]


def _tuple_expression(raw: JsonDict) -> n.TupleExpression:
    return n.TupleExpression(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        components=_tuple_components(raw),
        is_inline_array=opt_bool(_attributes(raw), "isInlineArray") or False,
    )


def _call_kind(attributes: JsonDict) -> str:
    if attributes.get("type_conversion"):
        return "typeConversion"
    if attributes.get("isStructConstructorCall"):
        return "structConstructorCall"
    return "functionCall"


def _call_names(attributes: JsonDict) -> list[str]:
    """Calls without named arguments have the names [null]."""
    names = opt_list(attributes, "names")
    if names is None or len(names) == 0 or any(name is None for name in names):
        return []
    return get_strs(attributes, "names")


def _function_call(raw: JsonDict) -> n.FunctionCall:
    attributes = _attributes(raw)
    children = _children(raw)
    return n.FunctionCall(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        kind=_call_kind(attributes),
        expression=convert_expression(_child(raw, 0)),
        arguments=[convert_expression(child) for child in children[1:]],
        names=_call_names(attributes),
    )


def _function_call_options(raw: JsonDict) -> n.FunctionCallOptions:
    return n.FunctionCallOptions(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        expression=convert_expression(_child(raw, 0)),
        names=get_strs(_attributes(raw), "names"),
        options=[convert_expression(child) for child in _children(raw)[1:]],
    )


def _new_expression(raw: JsonDict) -> n.NewExpression:
    return n.NewExpression(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        type_name=convert_type_name(_child(raw, 0)),
    )


def _member_access(raw: JsonDict) -> n.MemberAccess:
    return n.MemberAccess(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        expression=convert_expression(_child(raw, 0)),
        member_name=get_str(_attributes(raw), "member_name"),
        referenced_declaration=opt_int(_attributes(raw), "referencedDeclaration"),
    )


def _index_access(raw: JsonDict) -> n.IndexAccess:
    return n.IndexAccess(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        base_expression=convert_expression(_child(raw, 0)),
        index_expression=_opt_expression(_opt_child(raw, 1)),
    )


def _index_range_bounds(raw: JsonDict) -> tuple[JsonDict | None, JsonDict | None]:
    """
    The start and end of "x[start:end]", the children after the base that are present. When only
    one is, the null hint tells which, or without hints (solc 0.7) the source location: the colon
    is between the bound and the bracket farther from it.
    """
    base, *bounds = _children(raw)
    if len(bounds) != 1:
        return (bounds[0], bounds[1]) if bounds else (None, None)
    bound = bounds[0]
    attributes = _attributes(raw)
    if _is_null_hint(attributes, "startExpression") or _is_null_hint(attributes, "endExpression"):
        return (None, bound) if _is_null_hint(attributes, "startExpression") else (bound, None)
    bound_start, bound_end = _src_range(bound)
    after_open_bracket = bound_start - (_src_range(base)[1] + 1)
    before_close_bracket = _src_range(raw)[1] - 1 - bound_end
    return (None, bound) if after_open_bracket > before_close_bracket else (bound, None)


def _index_range_access(raw: JsonDict) -> n.IndexRangeAccess:
    start, end = _index_range_bounds(raw)
    return n.IndexRangeAccess(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        base_expression=convert_expression(_child(raw, 0)),
        start_expression=_opt_expression(start),
        end_expression=_opt_expression(end),
    )


def _identifier(raw: JsonDict) -> n.Identifier:
    attributes = _attributes(raw)
    return n.Identifier(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        name=get_str(attributes, "value"),
        referenced_declaration=opt_int(attributes, "referencedDeclaration"),
    )


def _elementary_type_name_expression(raw: JsonDict) -> n.ElementaryTypeNameExpression:
    type_name = _opt_child(raw, 0)
    if type_name is None:
        elementary = n.ElementaryTypeName(src=_src(raw), name=get_str(_attributes(raw), "value"))
    else:
        elementary = _elementary_type_name(type_name)
    return n.ElementaryTypeNameExpression(
        src=_src(raw), id=opt_int(raw, "id"), type_string=_type_string(raw), type_name=elementary
    )


def _literal_kind(attributes: JsonDict) -> str | None:
    """The literal kind is reported as "token"; boolean literals have the token true/false."""
    token = opt_str(attributes, "token")
    if token in ("true", "false"):
        return "bool"
    return token


def _literal(raw: JsonDict) -> n.Literal:
    attributes = _attributes(raw)
    return n.Literal(
        src=_src(raw),
        id=opt_int(raw, "id"),
        type_string=_type_string(raw),
        kind=_literal_kind(attributes),
        value=opt_str(attributes, "value"),
        hex_value=opt_str(attributes, "hexvalue"),
        subdenomination=opt_str(attributes, "subdenomination"),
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
    # Name used before solc 0.4.12
    "ElementaryTypenameExpression": _elementary_type_name_expression,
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
    attributes = _attributes(raw)
    return n.ElementaryTypeName(
        src=_src(raw),
        id=opt_int(raw, "id"),
        name=get_str(attributes, "name"),
        state_mutability=opt_str(attributes, "stateMutability"),
    )


def _user_defined_type_name(raw: JsonDict) -> n.UserDefinedTypeName:
    attributes = _attributes(raw)
    name = get_str(attributes, "name")
    # Old solc versions do not report the type
    return n.UserDefinedTypeName(
        src=_src(raw),
        id=opt_int(raw, "id"),
        name=name,
        type_string=opt_str(attributes, "type") or name,
        referenced_declaration=opt_int(attributes, "referencedDeclaration"),
    )


def _function_type_name(raw: JsonDict) -> n.FunctionTypeName:
    attributes = _attributes(raw)
    return n.FunctionTypeName(
        src=_src(raw),
        id=opt_int(raw, "id"),
        parameter_types=_parameter_list(_child(raw, 0)),
        return_parameter_types=_parameter_list(_child(raw, 1)),
        visibility=opt_str(attributes, "visibility"),
        state_mutability=state_mutability(attributes),
    )


def _mapping(raw: JsonDict) -> n.Mapping:
    return n.Mapping(
        src=_src(raw),
        id=opt_int(raw, "id"),
        key_type=convert_type_name(_child(raw, 0)),
        value_type=convert_type_name(_child(raw, 1)),
    )


def _array_type_name(raw: JsonDict) -> n.ArrayTypeName:
    return n.ArrayTypeName(
        src=_src(raw),
        id=opt_int(raw, "id"),
        base_type=convert_type_name(_child(raw, 0)),
        length=_opt_expression(_opt_child(raw, 1)),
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
    statements = [convert_statement(child) for child in _children(raw)]
    return n.Block(src=_src(raw), id=opt_int(raw, "id"), statements=statements)


def _unchecked_block(raw: JsonDict) -> n.UncheckedBlock:
    statements = [convert_statement(child) for child in _children(raw)]
    return n.UncheckedBlock(src=_src(raw), id=opt_int(raw, "id"), statements=statements)


def _placeholder(raw: JsonDict) -> n.PlaceholderStatement:
    return n.PlaceholderStatement(src=_src(raw), id=opt_int(raw, "id"))


def _if_statement(raw: JsonDict) -> n.IfStatement:
    return n.IfStatement(
        src=_src(raw),
        id=opt_int(raw, "id"),
        condition=convert_expression(_child(raw, 0)),
        true_body=convert_statement(_child(raw, 1)),
        false_body=_opt_statement(_opt_child(raw, 2)),
    )


def _while_statement(raw: JsonDict) -> n.WhileStatement:
    return n.WhileStatement(
        src=_src(raw),
        id=opt_int(raw, "id"),
        condition=convert_expression(_child(raw, 0)),
        body=convert_statement(_child(raw, 1)),
    )


def _do_while_statement(raw: JsonDict) -> n.DoWhileStatement:
    # Same children order as the while statement
    return n.DoWhileStatement(
        src=_src(raw),
        id=opt_int(raw, "id"),
        condition=convert_expression(_child(raw, 0)),
        body=convert_statement(_child(raw, 1)),
    )


_ForParts = tuple[JsonDict | None, JsonDict | None, JsonDict | None]

# The kinds of the initialization and loop expression of a for statement
_FOR_STATEMENT_KINDS = {
    "ExpressionStatement",
    "VariableDeclarationStatement",
    # Name used before solc 0.4.7
    "VariableDefinitionStatement",
}


def _at_most_one(raw: JsonDict, parts: list[JsonDict]) -> JsonDict | None:
    if len(parts) > 1:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} has misplaced statements")
    return parts[0] if parts else None


def _is_initialization(raw: JsonDict, part: JsonDict, body: JsonDict) -> bool:
    """
    Whether the only statement of a for statement without condition is its initialization. An
    expression statement can also be the loop expression: tell them apart with the null hints, or
    without hints (solc < 0.4.12 and 0.7) assume it is the one closest to it in the source.
    """
    attributes = _attributes(raw)
    if _kind(part) != "ExpressionStatement" or _is_null_hint(attributes, "loopExpression"):
        return True
    if _is_null_hint(attributes, "initializationExpression"):
        return False
    part_start, part_end = _src_range(part)
    after_for = part_start - (_src_range(raw)[0] + len("for"))
    return after_for <= _src_range(body)[0] - part_end


def _for_parts(raw: JsonDict, parts: list[JsonDict], body: JsonDict) -> _ForParts:
    """
    solc lists the parts of "for (init; condition; loop)" that are present, in this order. The
    initialization and the loop expression are statements, the condition is an expression.
    """
    conditions = [part for part in parts if _kind(part) not in _FOR_STATEMENT_KINDS]
    if len(conditions) > 1:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} has several conditions")
    if conditions:
        index = parts.index(conditions[0])
        before, after = parts[:index], parts[index + 1 :]
        return _at_most_one(raw, before), conditions[0], _at_most_one(raw, after)
    if len(parts) == 2:
        return parts[0], None, parts[1]
    if not parts:
        return None, None, None
    if _is_initialization(raw, parts[0], body):
        return parts[0], None, None
    return None, None, parts[0]


def _for_statement(raw: JsonDict) -> n.ForStatement:
    children = _children(raw)
    # The body is mandatory and always the last child
    if not 1 <= len(children) <= 4:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} has {len(children)} children")
    body = children[-1]
    init, condition, loop = _for_parts(raw, children[:-1], body)
    return n.ForStatement(
        src=_src(raw),
        id=opt_int(raw, "id"),
        initialization_expression=_opt_statement(init),
        condition=_opt_expression(condition),
        loop_expression=_opt_statement(loop),
        body=convert_statement(body),
    )


def _continue(raw: JsonDict) -> n.Continue:
    return n.Continue(src=_src(raw), id=opt_int(raw, "id"))


def _break(raw: JsonDict) -> n.Break:
    return n.Break(src=_src(raw), id=opt_int(raw, "id"))


def _return(raw: JsonDict) -> n.Return:
    return n.Return(
        src=_src(raw), id=opt_int(raw, "id"), expression=_opt_expression(_opt_child(raw, 0))
    )


def _throw(raw: JsonDict) -> n.Throw:
    return n.Throw(src=_src(raw), id=opt_int(raw, "id"))


def _emit_statement(raw: JsonDict) -> n.EmitStatement:
    return n.EmitStatement(
        src=_src(raw), id=opt_int(raw, "id"), event_call=convert_expression(_child(raw, 0))
    )


def _declarations_in_order(
    raw: JsonDict, declarations: list[n.VariableDeclaration]
) -> list[n.VariableDeclaration | None]:
    """
    Omitted variables, as in "(uint a, , uint c) = f()", are not in the children. Their position
    is only given by the ids of the variables assigned by the value, listed in the "assignments"
    attribute, which are null for the omitted ones.
    """
    assignments = opt_list(_attributes(raw), "assignments")
    if assignments is None or len(assignments) <= len(declarations):
        # Old solc versions report [null] for a declaration without value
        return list(declarations)
    by_id = {declaration.id: declaration for declaration in declarations}
    ordered = [None if a is None else by_id.get(a) for a in assignments]
    if sum(declaration is not None for declaration in ordered) != len(declarations):
        raise unexpected(_attributes(raw), "assignments", "the ids of the declared variables")
    return ordered


def _variable_declaration_statement(raw: JsonDict) -> n.VariableDeclarationStatement:
    # The declared variables, followed by the initial value if any
    children = _children(raw)
    declarations = [_variable_declaration(c) for c in children if _kind(c) == "VariableDeclaration"]
    values = [c for c in children if _kind(c) != "VariableDeclaration"]
    if len(values) > 1:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} has several initial values")
    return n.VariableDeclarationStatement(
        src=_src(raw),
        id=opt_int(raw, "id"),
        declarations=_declarations_in_order(raw, declarations),
        initial_value=convert_expression(values[0]) if values else None,
    )


def _expression_statement(raw: JsonDict) -> n.ExpressionStatement:
    return n.ExpressionStatement(
        src=_src(raw), id=opt_int(raw, "id"), expression=convert_expression(_child(raw, 0))
    )


def _try_catch_clause(raw: JsonDict) -> n.TryCatchClause:
    parameters = _parameter_lists(raw)
    return n.TryCatchClause(
        src=_src(raw),
        id=opt_int(raw, "id"),
        error_name=opt_str(_attributes(raw), "errorName") or "",
        parameters=parameters[0] if parameters else None,
        block=_block(_children_of_kind(raw, "Block")[0]),
    )


def _try_statement(raw: JsonDict) -> n.TryStatement:
    # The external call, followed by the clauses
    return n.TryStatement(
        src=_src(raw),
        id=opt_int(raw, "id"),
        external_call=convert_expression(_child(raw, 0)),
        clauses=[_try_catch_clause(child) for child in _children(raw)[1:]],
    )


def _inline_assembly(raw: JsonDict) -> n.InlineAssembly:
    return n.InlineAssembly(
        src=_src(raw),
        id=opt_int(raw, "id"),
        yul=None,
        operations=opt_str(_attributes(raw), "operations"),
        external_references=get_external_references(_attributes(raw)),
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
    "VariableDeclarationStatement": _variable_declaration_statement,
    # Name used before solc 0.4.7
    "VariableDefinitionStatement": _variable_declaration_statement,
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


# Children of a variable declaration that are neither its type nor its value
_VARIABLE_ANNOTATION_KINDS = {"OverrideSpecifier", "StructuredDocumentation"}


def _variable_type_and_value(raw: JsonDict) -> tuple[n.TypeName | None, n.Expression | None]:
    """The type name, omitted for "var" declarations, followed by the value if any."""
    type_names: list[JsonDict] = []
    values: list[JsonDict] = []
    for child in _children(raw):
        if _kind(child) in _TYPE_NAME_KINDS:
            type_names.append(child)
        elif _kind(child) not in _VARIABLE_ANNOTATION_KINDS:
            values.append(child)
    if len(type_names) > 1 or len(values) > 1:
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} has too many children")
    type_name = convert_type_name(type_names[0]) if type_names else None
    return type_name, convert_expression(values[0]) if values else None


def _variable_declaration(raw: JsonDict) -> n.VariableDeclaration:
    if _kind(raw) != "VariableDeclaration":
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} should be a VariableDeclaration")
    attributes = _attributes(raw)
    type_name, value = _variable_type_and_value(raw)
    return n.VariableDeclaration(
        src=_src(raw),
        id=opt_int(raw, "id"),
        name=get_str(attributes, "name"),
        type_name=type_name,
        value=value,
        type_string=opt_str(attributes, "type"),
        mutability=variable_mutability(attributes),
        visibility=opt_str(attributes, "visibility") or "internal",
        storage_location=opt_str(attributes, "storageLocation"),
        indexed=opt_bool(attributes, "indexed"),
        documentation=_documentation(raw),
    )


def _modifier_name(raw: JsonDict) -> n.Identifier:
    name = convert_expression(raw)
    if not isinstance(name, n.Identifier):
        raise ParsingError(f"Unexpected solc AST: {describe(raw)} should be an Identifier")
    return name


def _call_arguments(raw: JsonDict) -> list[n.Expression] | None:
    """
    The arguments of a modifier invocation or of a base constructor call in an inheritance
    specifier: the children after the name. None for "A" without parentheses, as opposed to "A()",
    which solc reports with a null "arguments" attribute, omitted in solc 0.7. Before solc 0.4.12,
    the node has no attributes and "A" is reported like "A()", as solc 0.4.12 to 0.4.21 do.
    """
    arguments = [convert_expression(child) for child in _children(raw)[1:]]
    if arguments or "attributes" not in raw:
        return arguments
    return None if _attributes(raw).get("arguments") is None else []


def _modifier_invocation(raw: JsonDict) -> n.ModifierInvocation:
    return n.ModifierInvocation(
        src=_src(raw),
        id=opt_int(raw, "id"),
        modifier_name=_modifier_name(_child(raw, 0)),
        arguments=_call_arguments(raw),
    )


def _function_definition(raw: JsonDict) -> n.FunctionDefinition:
    attributes = _attributes(raw)
    name = get_str(attributes, "name")
    # The parameters and return parameters, then the modifiers and the body
    parameters, return_parameters = _parameter_lists(raw)[:2]
    blocks = _children_of_kind(raw, "Block")
    return n.FunctionDefinition(
        src=_src(raw),
        id=opt_int(raw, "id"),
        name=name,
        kind=function_kind(attributes, name),
        state_mutability=state_mutability(attributes),
        visibility=function_visibility(attributes),
        virtual=opt_bool(attributes, "virtual") or False,
        parameters=parameters,
        return_parameters=return_parameters,
        modifiers=[_modifier_invocation(c) for c in _children_of_kind(raw, "ModifierInvocation")],
        body=_block(blocks[0]) if blocks else None,
        base_functions=get_ints(attributes, "baseFunctions")
        if "baseFunctions" in attributes
        else [],
        overrides=_overrides(raw),
        documentation=_documentation(raw),
    )


def _modifier_definition(raw: JsonDict) -> n.ModifierDefinition:
    attributes = _attributes(raw)
    blocks = _children_of_kind(raw, "Block")
    return n.ModifierDefinition(
        src=_src(raw),
        id=opt_int(raw, "id"),
        name=get_str(attributes, "name"),
        visibility=function_visibility(attributes),
        virtual=opt_bool(attributes, "virtual") or False,
        parameters=_parameter_lists(raw)[0],
        body=_block(blocks[0]) if blocks else None,
        overrides=_overrides(raw),
        documentation=_documentation(raw),
    )


def _event_definition(raw: JsonDict) -> n.EventDefinition:
    return n.EventDefinition(
        src=_src(raw),
        id=opt_int(raw, "id"),
        name=get_str(_attributes(raw), "name"),
        parameters=_parameter_lists(raw)[0],
        anonymous=opt_bool(_attributes(raw), "anonymous") or False,
    )


def _struct_definition(raw: JsonDict) -> n.StructDefinition:
    attributes = _attributes(raw)
    return n.StructDefinition(
        src=_src(raw),
        id=opt_int(raw, "id"),
        name=get_str(attributes, "name"),
        canonical_name=opt_str(attributes, "canonicalName"),
        members=[_variable_declaration(child) for child in _children(raw)],
    )


def _enum_value(raw: JsonDict) -> n.EnumValue:
    return n.EnumValue(src=_src(raw), id=opt_int(raw, "id"), name=get_str(_attributes(raw), "name"))


def _enum_definition(raw: JsonDict) -> n.EnumDefinition:
    attributes = _attributes(raw)
    return n.EnumDefinition(
        src=_src(raw),
        id=opt_int(raw, "id"),
        name=get_str(attributes, "name"),
        canonical_name=opt_str(attributes, "canonicalName"),
        members=[_enum_value(child) for child in _children(raw)],
    )


def _using_for_directive(raw: JsonDict) -> n.UsingForDirective:
    # The library, followed by the type if it is not "*"
    type_name = _opt_child(raw, 1)
    return n.UsingForDirective(
        src=_src(raw),
        id=opt_int(raw, "id"),
        library_name=_user_type_or_path(_child(raw, 0)),
        function_list=[],
        type_name=None if type_name is None else convert_type_name(type_name),
    )


def _inheritance_specifier(raw: JsonDict) -> n.InheritanceSpecifier:
    return n.InheritanceSpecifier(
        src=_src(raw),
        id=opt_int(raw, "id"),
        base_name=_user_type_or_path(_child(raw, 0)),
        arguments=_call_arguments(raw),
    )


_CONTRACT_PARTS: dict[str, Callable[[JsonDict], n.ContractPart]] = {
    "FunctionDefinition": _function_definition,
    "ModifierDefinition": _modifier_definition,
    "EventDefinition": _event_definition,
    "VariableDeclaration": _variable_declaration,
    "StructDefinition": _struct_definition,
    "EnumDefinition": _enum_definition,
    "UsingForDirective": _using_for_directive,
}


def _contract_kind(attributes: JsonDict) -> str | None:
    """contractKind was added in solc 0.4.12; before, only libraries are flagged."""
    kind = opt_str(attributes, "contractKind")
    if kind is None and attributes.get("isLibrary"):
        return "library"
    return kind


def _contract_definition(raw: JsonDict) -> n.ContractDefinition:
    attributes = _attributes(raw)
    parts: list[n.ContractPart] = []
    for child in _children(raw):
        kind = _kind(child)
        if kind in ("InheritanceSpecifier", "StructuredDocumentation"):
            continue
        converter = _CONTRACT_PARTS.get(kind)
        if converter is None:
            raise ParsingError(f"Unexpected solc AST: unknown contract item {describe(child)}")
        parts.append(converter(child))
    bases = _children_of_kind(raw, "InheritanceSpecifier")
    return n.ContractDefinition(
        src=_src(raw),
        id=opt_int(raw, "id"),
        name=get_str(attributes, "name"),
        contract_kind=_contract_kind(attributes),
        abstract=opt_bool(attributes, "abstract") or False,
        fully_implemented=get_bool(attributes, "fullyImplemented"),
        linearized_base_contracts=get_ints(attributes, "linearizedBaseContracts"),
        base_contracts=[_inheritance_specifier(base) for base in bases],
        nodes=parts,
        documentation=_documentation(raw),
    )


def _pragma_directive(raw: JsonDict) -> n.PragmaDirective:
    literals = get_strs(_attributes(raw), "literals")
    return n.PragmaDirective(src=_src(raw), id=opt_int(raw, "id"), literals=literals)


def _import_directive(raw: JsonDict) -> n.ImportDirective:
    # The legacy AST does not describe the imported symbols (symbolAliases is [null])
    attributes = _attributes(raw)
    return n.ImportDirective(
        src=_src(raw),
        id=opt_int(raw, "id"),
        absolute_path=opt_str(attributes, "absolutePath") or "",
        unit_alias=get_unit_alias(attributes),
        symbol_aliases=[],
    )


_SOURCE_UNIT_PARTS: dict[str, Callable[[JsonDict], n.SourceUnitPart]] = {
    "FunctionDefinition": _function_definition,
    "EventDefinition": _event_definition,
    "VariableDeclaration": _variable_declaration,
    "StructDefinition": _struct_definition,
    "EnumDefinition": _enum_definition,
    "UsingForDirective": _using_for_directive,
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
        absolute_path=opt_str(_attributes(raw), "absolutePath"),
        exported_symbols=get_exported_symbols(_attributes(raw)),
        nodes=[_source_unit_part(child) for child in _children(raw)],
    )


# endregion
