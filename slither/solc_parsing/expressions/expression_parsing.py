import logging
import re
from functools import singledispatch

from slither.core.declarations.contract import Contract
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.event import Event
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.enum import Enum
from slither.core.declarations.structure import Structure
from slither.core.declarations.function import Function
from slither.core.declarations.import_directive import Import
from slither.core.declarations.solidity_variables import (
    SOLIDITY_VARIABLES_COMPOSED,
    SolidityVariableComposed,
)
from slither.core.expressions import (
    CallExpression,
    ConditionalExpression,
    ElementaryTypeNameExpression,
    Identifier,
    IndexAccess,
    IndexRangeAccess,
    Literal,
    MemberAccess,
    NewArray,
    NewContract,
    NewElementaryType,
    SuperCallExpression,
    SuperIdentifier,
    TupleExpression,
    TypeConversion,
    UnaryOperation,
    UnaryOperationType,
)
from slither.core.expressions.assignment_operation import (
    AssignmentOperation,
    AssignmentOperationType,
)
from slither.core.expressions.binary_operation import (
    BinaryOperation,
    BinaryOperationType,
)
from slither.core.expressions.expression import Expression
from slither.core.solidity_types import (
    ArrayType,
    ElementaryType,
    UserDefinedType,
)
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.variables.variable import Variable
from slither.solc_parsing.ast import nodes as n

from slither.core.solidity_types.elementary_type import ElementaryTypeName
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.type_alias import TypeAlias
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.exceptions import ParsingError, VariableNotFound
from slither.solc_parsing.resolution.binding import bind, bind_super
from slither.solc_parsing.solidity_types.type_parsing import (
    UnknownType,
    parse_type,
    type_of_declaration,
)

logger = logging.getLogger("ExpressionParsing")


def _elementary_common_type(type_string: str | None) -> ElementaryType | None:
    """The type solc converts both operands of a binary operation to, if it is elementary"""
    if type_string is None or type_string not in ElementaryTypeName or type_string == "var":
        return None
    return ElementaryType(type_string)


# region Filtering
###################################################################################
###################################################################################


def filter_name(value: str) -> str:
    value = value.replace(" memory", "")
    value = value.replace(" storage", "")
    value = value.replace(" external", "")
    value = value.replace(" internal", "")
    value = value.replace("struct ", "")
    value = value.replace("contract ", "")
    value = value.replace("enum ", "")
    value = value.replace(" ref", "")
    value = value.replace(" pointer", "")
    value = value.replace(" pure", "")
    value = value.replace(" view", "")
    value = value.replace(" constant", "")
    value = value.replace(" payable", "")
    value = value.replace("function (", "function(")
    value = value.replace("returns (", "returns(")
    value = value.replace(" calldata", "")

    # remove the text remaining after functio(...)
    # which should only be ..returns(...)
    # nested parenthesis so we use a system of counter on parenthesis
    idx = value.find("(")
    if idx:
        counter = 1
        max_idx = len(value)
        while counter:
            assert idx < max_idx
            idx = idx + 1
            if value[idx] == "(":
                counter += 1
            elif value[idx] == ")":
                counter -= 1
        value = value[: idx + 1]
    return value


# endregion

###################################################################################
###################################################################################
# region Parsing
###################################################################################
###################################################################################


def _add_reference(declaration: SourceMapping, reference: SourceMapping) -> None:
    """Record that reference, whose location was set, refers to declaration"""
    assert reference.source_mapping is not None
    declaration.references.append(reference.source_mapping)


def _type_string(node: n.ExpressionNode) -> str:
    if node.type_string is None:
        raise ParsingError(f"solc did not report the type of the expression at {node.src}")
    return node.type_string


def _call_options(
    options: n.FunctionCallOptions, caller_context: CallerContextExpression
) -> dict[str, Expression]:
    """Options of a call using the syntax {gas: , value: , salt: }."""
    return {
        name: parse_expression(option, caller_context)
        for name, option in zip(options.names, options.options, strict=True)
    }


def _parse_type_conversion(
    expression: n.FunctionCall, caller_context: CallerContextExpression
) -> TypeConversion:
    callee = expression.expression
    type_call = None
    if isinstance(callee, (n.Identifier, n.MemberAccess)):
        type_call = type_of_declaration(callee.referenced_declaration, caller_context)
    if type_call is None:
        # An elementary type, as in "uint8(x)" or "address payable(x)"
        type_call = parse_type(UnknownType(_type_string(expression)), caller_context)
    if len(expression.arguments) != 1:
        raise ParsingError(f"Type conversion with several arguments at {expression.src}")
    converted = parse_expression(expression.arguments[0], caller_context)
    conversion = TypeConversion(converted, type_call)
    conversion.set_offset(expression.src, caller_context.compilation_unit)
    if isinstance(type_call, UserDefinedType):
        _add_reference(type_call.type, conversion)
    return conversion


def _is_internal_function_type(type_string: str | None) -> bool:
    """`function (...) ... returns (...)` without `external`, as solc prints function types."""
    if type_string is None or not type_string.startswith("function ("):
        return False
    depth = 0
    for index, char in enumerate(type_string):
        depth += {"(": 1, ")": -1}.get(char, 0)
        if char == ")" and depth == 0:
            qualifiers = type_string[index + 1 :].split(" returns ")[0]
            return "external" not in qualifiers.split()
    return False


def _callee_declaration(callee: n.Expression, caller_context: CallerContextExpression) -> object:
    if isinstance(callee, n.FunctionCallOptions):
        callee = callee.expression
    if not isinstance(callee, (n.Identifier, n.MemberAccess)):
        return None
    if callee.referenced_declaration is None:
        return None
    return caller_context.slither_parser.declarations.get(callee.referenced_declaration)


def _calls_function_value(
    expression: n.FunctionCall, caller_context: CallerContextExpression
) -> bool:
    """See CallExpression.calls_function_value"""
    callee = expression.expression
    if expression.kind != "functionCall":
        return False
    if isinstance(callee, (n.Identifier, n.FunctionCallOptions, n.NewExpression)):
        # A named function, an external call with options or a `new`
        return False
    if isinstance(callee, n.MemberAccess):
        # A struct member of internal function type, not a function
        declaration = _callee_declaration(callee, caller_context)
        if not isinstance(declaration, Variable):
            return False
    return _is_internal_function_type(callee.type_string)


def _attached_function(
    expression: n.FunctionCall, caller_context: CallerContextExpression
) -> Function | None:
    """See CallExpression.attached_function"""
    callee = expression.expression
    if expression.kind != "functionCall" or not isinstance(callee, n.MemberAccess):
        return None
    if (callee.expression.type_string or "").startswith("type("):
        # L.f(x) or C.f(x): the base is not a value
        return None
    declaration = _callee_declaration(callee, caller_context)
    if isinstance(declaration, FunctionContract) and not declaration.contract.is_library:
        # A method of a contract value: an external call
        return None
    return declaration if isinstance(declaration, Function) else None


def _declared_names(
    expression: n.FunctionCall, caller_context: CallerContextExpression
) -> list[str] | None:
    """See CallExpression.declared_names"""
    if not expression.names:
        return None
    declaration = _callee_declaration(expression.expression, caller_context)
    parameters: list[object] = []
    if isinstance(declaration, (Function, CustomError)):
        parameters = list(declaration.parameters)
    elif isinstance(declaration, Event):
        parameters = list(declaration.elems)
    elif isinstance(declaration, Structure):
        parameters = list(declaration.elems_ordered)
    names = [getattr(parameter, "name", None) for parameter in parameters]
    if sorted(str(name) for name in names) != sorted(expression.names):
        return None
    return [str(name) for name in names]


def parse_call(
    expression: n.FunctionCall, caller_context: CallerContextExpression
) -> CallExpression | TypeConversion:
    if expression.is_type_conversion:
        return _parse_type_conversion(expression, caller_context)

    type_return = _type_string(expression)
    called = parse_expression(expression.expression, caller_context)
    arguments = [parse_expression(a, caller_context) for a in expression.arguments]

    if isinstance(called, SuperIdentifier):
        super_call = SuperCallExpression(called, arguments, type_return)
        super_call.set_offset(expression.src, caller_context.compilation_unit)
        return super_call

    call_expression = CallExpression(called, arguments, type_return, names=expression.names or None)
    call_expression.set_offset(expression.src, caller_context.compilation_unit)
    call_expression.calls_function_value = _calls_function_value(expression, caller_context)
    call_expression.attached_function = _attached_function(expression, caller_context)
    call_expression.declared_names = _declared_names(expression, caller_context)

    # The gas/value/salt information is only available here if the syntax {gas:, value:} was used
    # For .gas().value(), the members are function calls, converted later (see convert.py)
    if isinstance(expression.expression, n.FunctionCallOptions):
        options = _call_options(expression.expression, caller_context)
        call_expression.call_gas = options.get("gas")
        call_expression.call_value = options.get("value")
        call_expression.call_salt = options.get("salt")
    return call_expression


def parse_super_name(expression: n.MemberAccess) -> str:
    arguments = _type_string(expression)
    assert arguments.startswith("function ")
    # remove function (...()
    arguments = arguments[len("function ") :]

    arguments = filter_name(arguments)
    if " " in arguments:
        arguments = arguments[: arguments.find(" ")]

    return expression.member_name + arguments


def _user_defined_op_call(
    caller_context: CallerContextExpression,
    node: n.UnaryOperation | n.BinaryOperation,
    function_id: int,
    args: list[Expression],
) -> CallExpression:
    var = bind(function_id, None, caller_context)
    identifier = Identifier(var)
    identifier.set_offset(node.src, caller_context.compilation_unit)

    _add_reference(var, identifier)

    call = CallExpression(identifier, args, _type_string(node))
    call.set_offset(node.src, caller_context.compilation_unit)
    return call


def _identifier_from_declaration(
    name: str | None,
    node: n.ASTNode,
    referenced_declaration: int | None,
    caller_context: CallerContextExpression,
) -> Identifier:
    var = bind(referenced_declaration, name, caller_context)
    identifier = Identifier(var)
    identifier.set_offset(node.src, caller_context.compilation_unit)
    _add_reference(var, identifier)
    return identifier


def parse_modifier_invocation(
    invocation: n.ModifierInvocation, caller_context: CallerContextExpression
) -> CallExpression:
    name = invocation.modifier_name
    if isinstance(name, n.IdentifierPath):
        # Introduced with solc 0.8
        called: Expression = _identifier_from_declaration(
            name.name, name, name.referenced_declaration, caller_context
        )
    else:
        called = parse_expression(name, caller_context)
    arguments = [parse_expression(a, caller_context) for a in invocation.arguments or []]
    call = CallExpression(called, arguments, "Modifier")
    call.set_offset(invocation.src, caller_context.compilation_unit)
    return call


def parse_expression(
    expression: n.Expression, caller_context: CallerContextExpression
) -> Expression:
    #  Expression
    #    = Expression ('++' | '--')
    #    | NewExpression
    #    | IndexAccess
    #    | MemberAccess
    #    | FunctionCall
    #    | '(' Expression ')'
    #    | ('!' | '~' | 'delete' | '++' | '--' | '+' | '-') Expression
    #    | Expression '**' Expression
    #    | Expression ('*' | '/' | '%') Expression
    #    | Expression ('+' | '-') Expression
    #    | Expression ('<<' | '>>') Expression
    #    | Expression '&' Expression
    #    | Expression '^' Expression
    #    | Expression '|' Expression
    #    | Expression ('<' | '>' | '<=' | '>=') Expression
    #    | Expression ('==' | '!=') Expression
    #    | Expression '&&' Expression
    #    | Expression '||' Expression
    #    | Expression '?' Expression ':' Expression
    #    | Expression ('=' | '|=' | '^=' | '&=' | '<<=' | '>>=' | '+=' | '-=' | '*=' | '/=' | '%=') Expression
    #    | PrimaryExpression
    assert isinstance(caller_context, CallerContextExpression)
    parsed = _parse(expression, caller_context)
    if parsed.type_string is None:
        parsed.type_string = expression.type_string
    return parsed


@singledispatch
def _parse(expression: n.Expression, caller_context: CallerContextExpression) -> Expression:
    raise ParsingError(f"Expression not parsed {type(expression).__name__}")


@_parse.register
def _parse_unary_operation(
    expression: n.UnaryOperation, caller_context: CallerContextExpression
) -> Expression:
    operand = parse_expression(expression.sub_expression, caller_context)
    if expression.function is not None:
        return _user_defined_op_call(caller_context, expression, expression.function, [operand])

    operation_type = UnaryOperationType.get_type(expression.operator, expression.prefix)
    unary_op = UnaryOperation(operand, operation_type)
    unary_op.set_offset(expression.src, caller_context.compilation_unit)
    return unary_op


_SHORT_CIRCUIT = (BinaryOperationType.ANDAND, BinaryOperationType.OROR)

# Binary operators that can neither revert nor have side effects on their own
_SAFE_BINARY_OPERATIONS = (
    BinaryOperationType.LESS,
    BinaryOperationType.GREATER,
    BinaryOperationType.LESS_EQUAL,
    BinaryOperationType.GREATER_EQUAL,
    BinaryOperationType.EQUAL,
    BinaryOperationType.NOT_EQUAL,
    BinaryOperationType.ANDAND,
    BinaryOperationType.OROR,
    BinaryOperationType.AND,
    BinaryOperationType.OR,
    BinaryOperationType.CARET,
)


_CHECKED_OPERATIONS = (
    BinaryOperationType.ADDITION,
    BinaryOperationType.SUBTRACTION,
    BinaryOperationType.MULTIPLICATION,
    BinaryOperationType.POWER,
)


def _binary_may_revert(expression: BinaryOperation, checked: bool) -> bool:
    """Whether the operator itself may revert (not its operands)."""
    if expression.type in _SAFE_BINARY_OPERATIONS:
        return False
    if expression.type in _CHECKED_OPERATIONS:
        return checked
    if expression.type in (BinaryOperationType.DIVISION, BinaryOperationType.MODULO):
        divisor = expression.expression_right
        return not (
            isinstance(divisor, Literal)
            and str(divisor.value).isdigit()
            and int(str(divisor.value)) > 0
        )
    return expression.type not in (
        BinaryOperationType.LEFT_SHIFT,
        BinaryOperationType.RIGHT_SHIFT,
        BinaryOperationType.RIGHT_SHIFT_ARITHMETIC,
    )


def _own_effects_and_operands(
    expression: Expression, checked: bool
) -> tuple[bool, list[Expression]]:
    """Whether the expression itself (not its operands) may revert or have effects,
    and its operands"""
    if isinstance(expression, Literal | Identifier | ElementaryTypeNameExpression):
        return False, []
    if isinstance(expression, UnaryOperation):
        safe = (UnaryOperationType.BANG, UnaryOperationType.TILD)
        return expression.type not in safe, [expression.expression]
    if isinstance(expression, BinaryOperation):
        return _binary_may_revert(expression, checked), expression.expressions
    if isinstance(expression, MemberAccess):
        return False, [expression.expression]
    if isinstance(expression, TupleExpression):
        return False, [e for e in expression.expressions if e]
    return True, []


def _may_revert_or_have_effects(expression: Expression, checked: bool) -> bool:
    """Conservative: False only for reads, comparisons and operations that cannot revert.

    `checked` tells whether arithmetic reverts on overflow (solc >= 0.8.0).
    """
    has_effects, operands = _own_effects_and_operands(expression, checked)
    return has_effects or any(_may_revert_or_have_effects(e, checked) for e in operands)


def _has_control_flow(caller_context: CallerContextExpression) -> bool:
    """Whether the expression is in a function body, whose CFG can branch on a conditional.

    State and top level variable initializers are evaluated as a single expression.
    """
    from slither.solc_parsing.declarations.function import FunctionSolc

    return isinstance(caller_context, FunctionSolc)


def _has_checked_arithmetic(caller_context: CallerContextExpression) -> bool:
    version = caller_context.compilation_unit.solc_version
    if not version:
        return True
    major, minor = (int(part) for part in version.split(".")[:2])
    return (major, minor) >= (0, 8)


def _short_circuit(
    left: Expression,
    right: Expression,
    operation_type: BinaryOperationType,
    src: str,
    caller_context: CallerContextExpression,
) -> ConditionalExpression:
    """`a && b` evaluates `b` only when `a` holds: it is `a ? b : false` (`a ? true : b` for ||).

    Used when `b` may revert or has side effects, so that SlithIR does not evaluate it
    unconditionally.
    """
    is_and = operation_type is BinaryOperationType.ANDAND
    constant = Literal("false" if is_and else "true", ElementaryType("bool"), short_circuit=True)
    constant.set_offset(src, caller_context.compilation_unit)
    if is_and:
        conditional = ConditionalExpression(left, right, constant, short_circuit=True)
    else:
        conditional = ConditionalExpression(left, constant, right, short_circuit=True)
    conditional.set_offset(src, caller_context.compilation_unit)
    return conditional


@_parse.register
def _parse_binary_operation(
    expression: n.BinaryOperation, caller_context: CallerContextExpression
) -> Expression:
    left = parse_expression(expression.left_expression, caller_context)
    right = parse_expression(expression.right_expression, caller_context)
    if expression.function is not None:
        return _user_defined_op_call(caller_context, expression, expression.function, [left, right])

    operation_type = BinaryOperationType.get_type(expression.operator)
    if (
        operation_type in _SHORT_CIRCUIT
        and _has_control_flow(caller_context)
        and _may_revert_or_have_effects(right, _has_checked_arithmetic(caller_context))
    ):
        return _short_circuit(left, right, operation_type, expression.src, caller_context)
    binary_op = BinaryOperation(left, right, operation_type)
    binary_op.common_type = _elementary_common_type(expression.common_type)
    binary_op.set_offset(expression.src, caller_context.compilation_unit)
    return binary_op


@_parse.register
def _parse_function_call(
    expression: n.FunctionCall, caller_context: CallerContextExpression
) -> Expression:
    return parse_call(expression, caller_context)


@_parse.register
def _parse_function_call_options(
    expression: n.FunctionCallOptions, caller_context: CallerContextExpression
) -> Expression:
    # call/gas info are handled in parse_call
    # Any expression of an external function type takes options, as in `fs[0]{value: 1}()`
    return parse_expression(expression.expression, caller_context)


@_parse.register
def _parse_tuple_expression(
    expression: n.TupleExpression, caller_context: CallerContextExpression
) -> Expression:
    # Omitted components, as in "(a, , c) = (1, 2, 3)", are None
    components = [
        None if component is None else parse_expression(component, caller_context)
        for component in expression.components
    ]
    t = TupleExpression(components, _inline_array_type(expression, caller_context))
    t.set_offset(expression.src, caller_context.compilation_unit)
    return t


_DATA_LOCATION = re.compile(r" (?:memory|storage|calldata)(?: (?:pointer|ref|slice))?")
_LAST_DIMENSION = re.compile(r"\[(\d*)\]$")


def _inline_array_type(
    expression: n.TupleExpression, caller_context: CallerContextExpression
) -> ArrayType | None:
    """The type solc gives to the array literal `[a, b]` (its elements have a common type)."""
    if not expression.is_inline_array:
        return None
    # As "uint8[2] memory[3] memory": the data locations are dropped, the dimensions are read
    # here (outermost last) and the base type is resolved like any other type name
    text = _DATA_LOCATION.sub("", _type_string(expression))
    dimensions: list[str] = []
    while (dimension := _LAST_DIMENSION.search(text)) is not None:
        dimensions.insert(0, dimension.group(1))
        text = text[: dimension.start()]
    if not dimensions:
        raise ParsingError(f"Array literal of type {_type_string(expression)} at {expression.src}")
    array_type: Type = parse_type(UnknownType(text), caller_context)
    for length in dimensions:
        array_type = ArrayType(
            array_type, Literal(length, ElementaryType("uint256")) if length else None
        )
    assert isinstance(array_type, ArrayType)
    return array_type


@_parse.register
def _parse_conditional(
    expression: n.Conditional, caller_context: CallerContextExpression
) -> Expression:
    conditional = ConditionalExpression(
        parse_expression(expression.condition, caller_context),
        parse_expression(expression.true_expression, caller_context),
        parse_expression(expression.false_expression, caller_context),
    )
    conditional.set_offset(expression.src, caller_context.compilation_unit)
    return conditional


@_parse.register
def _parse_assignment(
    expression: n.Assignment, caller_context: CallerContextExpression
) -> Expression:
    assignment = AssignmentOperation(
        parse_expression(expression.left_hand_side, caller_context),
        parse_expression(expression.right_hand_side, caller_context),
        AssignmentOperationType.get_type(expression.operator),
        expression.type_string,
    )
    assignment.set_offset(expression.src, caller_context.compilation_unit)
    return assignment


def _literal_type(literal: n.Literal, value: str) -> ElementaryType:
    type_string = literal.type_string
    if type_string is None:
        # solc did not report the type of some literals, such as array lengths before 0.5.5
        if literal.kind is not None:
            type_string = {"number": "int_const ", "bool": "bool"}.get(literal.kind, "string")
        else:
            type_string = "int_const " if value.isdecimal() else "string"
    if type_string.startswith(("rational_const ", "int_const ")):
        return ElementaryType("uint256")
    if type_string.startswith("bool"):
        return ElementaryType("bool")
    if type_string.startswith("address"):
        return ElementaryType("address")
    return ElementaryType("string")


@_parse.register
def _parse_literal(expression: n.Literal, caller_context: CallerContextExpression) -> Expression:
    value = expression.value
    subdenomination = None
    hex_written = value is None
    if value is not None and value != "":
        subdenomination = expression.subdenomination or None
    elif value is None:
        # hex literals, see https://docs.soliditylang.org/en/v0.4.25/types.html#hexadecimal-literals
        if expression.hex_value is None:
            raise ParsingError(f"Literal without value at {expression.src}")
        value = "0x" + expression.hex_value
    literal_type = _literal_type(expression, value)
    # solc only gives the hex value of string literals that are not valid UTF-8
    hex_written = hex_written and literal_type.name == "string"
    literal = Literal(value, literal_type, subdenomination, hex_written)
    literal.set_offset(expression.src, caller_context.compilation_unit)
    return literal


@_parse.register
def _parse_identifier(
    expression: n.Identifier, caller_context: CallerContextExpression
) -> Expression:
    value = expression.name
    t = expression.type_string
    if t is not None and t != "":
        found = re.findall(r"(?:struct|enum|function|modifier) \(([\[\] ()a-zA-Z0-9\.,_]*)\)", t)
        assert len(found) <= 1
        if found:
            value = value + "(" + found[0] + ")"
            value = filter_name(value)

    return _identifier_from_declaration(
        value, expression, expression.referenced_declaration, caller_context
    )


def _denoted_type(expression: Expression) -> Type | None:
    """The type that a type expression (`uint`, `C`, `S`, `E`, `T[2]`) denotes."""
    if isinstance(expression, ElementaryTypeNameExpression):
        return expression.type
    value = expression.value if isinstance(expression, Identifier) else None
    if isinstance(value, Contract | Structure | Enum):
        return UserDefinedType(value)
    if isinstance(value, TypeAlias):
        return value
    return None


def _denoted_array_type(
    expression: n.IndexAccess, caller_context: CallerContextExpression
) -> ArrayType | None:
    if not (expression.type_string or "").startswith("type("):
        return None
    element = _denoted_type(parse_expression(expression.base_expression, caller_context))
    if element is None:
        return None
    index = expression.index_expression
    length = None if index is None else parse_expression(index, caller_context)
    return ArrayType(element, length)


@_parse.register
def _parse_index_access(
    expression: n.IndexAccess, caller_context: CallerContextExpression
) -> Expression:
    # An index access denotes an array type in the type arguments of abi.decode, as in
    # abi.decode(data, (C[], uint[2][]))
    array_type = _denoted_array_type(expression, caller_context)
    if array_type is not None:
        type_expression = ElementaryTypeNameExpression(array_type)
        type_expression.set_offset(expression.src, caller_context.compilation_unit)
        return type_expression
    if expression.index_expression is None:
        ret = parse_expression(expression.base_expression, caller_context)
        # Nested array are not yet available in abi.decode
        if isinstance(ret, ElementaryTypeNameExpression):
            old_type = ret.type
            ret.type = ArrayType(old_type, None)
        return ret

    left_expression = parse_expression(expression.base_expression, caller_context)
    right_expression = parse_expression(expression.index_expression, caller_context)
    index = IndexAccess(left_expression, right_expression)
    index.set_offset(expression.src, caller_context.compilation_unit)
    return index


def _parse_super_member(
    expression: n.MemberAccess, caller_context: CallerContextExpression
) -> SuperIdentifier:
    # solc binds the member in the linearization of the contract declaring the body, which is
    # not the one the body is analyzed in for an inherited function
    static = caller_context.slither_parser.declarations.get(expression.referenced_declaration)
    super_name = static.full_name if isinstance(static, Function) else parse_super_name(expression)
    var = bind_super(super_name, caller_context)
    if var is None:
        raise VariableNotFound(f"super.{super_name} is not declared at {expression.src}")
    sup = SuperIdentifier(var)
    sup.set_offset(expression.src, caller_context.compilation_unit)
    _add_reference(var, sup)
    return sup


def _is_module(expression: n.Expression, caller_context: CallerContextExpression) -> bool:
    """True if expression names a source unit imported with "import 'f' as M" """
    if not isinstance(expression, (n.Identifier, n.MemberAccess)):
        return False
    declaration = caller_context.slither_parser.declarations.get(expression.referenced_declaration)
    return isinstance(declaration, Import)


def _is_super(expression: n.Expression, caller_context: CallerContextExpression) -> bool:
    """True if expression is the builtin `super`, possibly parenthesized as in `(super).f`"""
    while (
        isinstance(expression, n.TupleExpression)
        and not expression.is_inline_array
        and len(expression.components) == 1
        and expression.components[0] is not None
    ):
        expression = expression.components[0]
    if not isinstance(expression, n.Identifier) or expression.name != "super":
        return False
    declarations = caller_context.slither_parser.declarations
    return declarations.get(expression.referenced_declaration) is None


@_parse.register
def _parse_member_access(
    expression: n.MemberAccess, caller_context: CallerContextExpression
) -> Expression:
    if _is_module(expression.expression, caller_context):
        # "M.X" where M is an imported source unit denotes the declaration X
        return _identifier_from_declaration(
            expression.member_name, expression, expression.referenced_declaration, caller_context
        )
    if _is_super(expression.expression, caller_context):
        return _parse_super_member(expression, caller_context)
    member_expression = parse_expression(expression.expression, caller_context)

    member_access = MemberAccess(
        expression.member_name,
        expression.type_string,
        member_expression,
    )
    member_access.set_offset(expression.src, caller_context.compilation_unit)
    # Only convert to SolidityVariableComposed if the base expression is NOT
    # a user-defined variable. This prevents a mistake like a parameter struct
    # named "self" in a function with a balance field being treated as Vyper's self.balance.
    is_user_defined = isinstance(member_expression, Identifier) and isinstance(
        member_expression.value,
        Variable,
    )
    if str(member_access) in SOLIDITY_VARIABLES_COMPOSED and not is_user_defined:
        id_idx = Identifier(SolidityVariableComposed(str(member_access)))
        id_idx.set_offset(expression.src, caller_context.compilation_unit)
        return id_idx
    return member_access


@_parse.register
def _parse_elementary_type_name_expression(
    expression: n.ElementaryTypeNameExpression, caller_context: CallerContextExpression
) -> Expression:
    # nop exression
    # uint;
    t = parse_type(UnknownType(expression.type_name.name), caller_context)
    e = ElementaryTypeNameExpression(t)
    e.set_offset(expression.src, caller_context.compilation_unit)
    return e


@_parse.register
def _parse_new_expression(
    expression: n.NewExpression, caller_context: CallerContextExpression
) -> Expression:
    # NewExpression is not a root expression, it's always the child of another expression
    type_name = expression.type_name
    new: Expression
    if isinstance(type_name, n.ArrayTypeName):
        array_type = parse_type(type_name, caller_context)
        assert isinstance(array_type, ArrayType)
        new = NewArray(array_type)
    elif isinstance(type_name, n.ElementaryTypeName):
        new = NewElementaryType(ElementaryType(type_name.name))
    elif isinstance(type_name, n.UserDefinedTypeName):
        contract_type = parse_type(type_name, caller_context)
        assert isinstance(contract_type, UserDefinedType)
        new = NewContract(contract_type)
    else:
        raise ParsingError(f"Unexpected type in new expression at {expression.src}")
    new.set_offset(expression.src, caller_context.compilation_unit)
    return new


@_parse.register
def _parse_index_range_access(
    expression: n.IndexRangeAccess, caller_context: CallerContextExpression
) -> Expression:
    base = parse_expression(expression.base_expression, caller_context)
    start = expression.start_expression
    end = expression.end_expression
    index_range = IndexRangeAccess(
        base,
        None if start is None else parse_expression(start, caller_context),
        None if end is None else parse_expression(end, caller_context),
    )
    index_range.set_offset(expression.src, caller_context.compilation_unit)
    return index_range
