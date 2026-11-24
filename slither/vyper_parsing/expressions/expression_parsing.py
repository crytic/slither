from collections.abc import Sequence
from typing import TYPE_CHECKING, Protocol
from collections import deque
from slither.core.declarations.solidity_variables import (
    SOLIDITY_VARIABLES_COMPOSED,
    SolidityVariableComposed,
)
from slither.core.declarations import SolidityFunction, FunctionContract
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.core.expressions import (
    CallExpression,
    ElementaryTypeNameExpression,
    Identifier,
    IndexAccess,
    Literal,
    MemberAccess,
    SelfIdentifier,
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
from slither.core.solidity_types import (
    ArrayType,
    ElementaryType,
    UserDefinedType,
)
from slither.core.declarations.contract import Contract
from slither.vyper_parsing.expressions.find_variable import find_variable
from slither.vyper_parsing.type_parsing import parse_type
from slither.all_exceptions import ParsingError
from slither.vyper_parsing.ast.types import (
    Int,
    Call,
    Attribute,
    Name,
    Tuple,
    Hex,
    BinOp,
    Str,
    Assert,
    Compare,
    UnaryOp,
    Subscript,
    NameConstant,
    VyDict,
    Bytes,
    BoolOp,
    Assign,
    AugAssign,
    VyList,
    Raise,
    ASTNode,
    Index,
)

if TYPE_CHECKING:
    from slither.core.expressions.expression import Expression


class _Typed(Protocol):
    """A return value description: a return variable, a builtin's return type or a member access"""

    @property
    def type(self) -> object: ...


def vars_to_typestr(rets: Sequence[_Typed] | None) -> str:
    if rets is None:
        return "tuple()"
    if len(rets) == 1:
        return str(rets[0].type)
    return f"tuple({','.join(str(ret.type) for ret in rets)})"


def parse_expression(
    expression: ASTNode, caller_context: FunctionContract | Contract
) -> "Expression":
    if isinstance(expression, Int):
        literal = Literal(str(expression.value), ElementaryType("uint256"))
        literal.set_offset(expression.src, caller_context.compilation_unit)
        return literal

    if isinstance(expression, Hex):
        # TODO this is an implicit conversion and could potentially be bytes20 or other? https://github.com/vyperlang/vyper/issues/3580
        literal = Literal(str(expression.value), ElementaryType("address"))
        literal.set_offset(expression.src, caller_context.compilation_unit)
        return literal

    if isinstance(expression, Str):
        literal = Literal(str(expression.value), ElementaryType("string"))
        literal.set_offset(expression.src, caller_context.compilation_unit)
        return literal

    if isinstance(expression, Bytes):
        literal = Literal(str(expression.value), ElementaryType("bytes"))
        literal.set_offset(expression.src, caller_context.compilation_unit)
        return literal

    if isinstance(expression, NameConstant):
        assert str(expression.value) in ["True", "False"]
        literal = Literal(str(expression.value), ElementaryType("bool"))
        literal.set_offset(expression.src, caller_context.compilation_unit)
        return literal

    if isinstance(expression, Call):
        called = parse_expression(expression.func, caller_context)
        if isinstance(called, Identifier) and isinstance(called.value, SolidityFunction):
            if called.value.name == "empty()":
                type_to = parse_type(expression.args[0], caller_context)
                # TODO figure out how to represent this type argument
                parsed_expr = CallExpression(called, [], str(type_to))
                parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
                return parsed_expr

            if called.value.name == "convert()":
                arg = parse_expression(expression.args[0], caller_context)
                type_to = parse_type(expression.args[1], caller_context)
                parsed_expr = TypeConversion(arg, type_to)
                parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
                return parsed_expr

            if called.value.name == "min_value()":
                type_to = parse_type(expression.args[0], caller_context)
                if not isinstance(type_to, ElementaryType):
                    raise ParsingError(f"min_value of a non elementary type {type_to}")
                member_type = str(type_to)
                # TODO return Literal
                parsed_expr = MemberAccess(
                    "min",
                    member_type,
                    CallExpression(
                        Identifier(SolidityFunction("type()")),
                        [ElementaryTypeNameExpression(type_to)],
                        member_type,
                    ),
                )
                parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
                return parsed_expr

            if called.value.name == "max_value()":
                type_to = parse_type(expression.args[0], caller_context)
                if not isinstance(type_to, ElementaryType):
                    raise ParsingError(f"max_value of a non elementary type {type_to}")
                member_type = str(type_to)
                # TODO return Literal
                parsed_expr = MemberAccess(
                    "max",
                    member_type,
                    CallExpression(
                        Identifier(SolidityFunction("type()")),
                        [ElementaryTypeNameExpression(type_to)],
                        member_type,
                    ),
                )
                parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
                return parsed_expr

            # `raw_call` and `send` are treated specially in order to force `extract_tmp_call` to treat this as a `HighLevelCall` which will be converted
            # to a `LowLevelCall` by `convert_to_low_level`. This is an artifact of the late conversion of Solidity...
            if called.value.name == "raw_call()":
                args = [parse_expression(a, caller_context) for a in expression.args]
                call = CallExpression(
                    MemberAccess("raw_call", "tuple(bool,bytes32)", args[0]),
                    args[1:],
                    "tuple(bool,bytes32)",
                )
                call.set_offset(expression.src, caller_context.compilation_unit)
                call.call_value = next(
                    iter(
                        parse_expression(x.value, caller_context)
                        for x in expression.keywords
                        if x.arg == "value"
                    ),
                    None,
                )
                call.call_gas = next(
                    iter(
                        parse_expression(x.value, caller_context)
                        for x in expression.keywords
                        if x.arg == "gas"
                    ),
                    None,
                )
                # TODO handle `max_outsize` keyword

                return call

            if called.value.name == "send()":
                args = [parse_expression(a, caller_context) for a in expression.args]
                call = CallExpression(
                    MemberAccess("send", "tuple()", args[0]),
                    args[1:],
                    "tuple()",
                )
                call.set_offset(expression.src, caller_context.compilation_unit)

                return call

        if expression.args and isinstance(expression.args[0], VyDict):
            arguments = []
            for val in expression.args[0].values:
                arguments.append(parse_expression(val, caller_context))
        else:
            arguments = [parse_expression(a, caller_context) for a in expression.args]

        rets: Sequence[_Typed] | None = None
        # Since the AST lacks the type of the return values, we recover it. https://github.com/vyperlang/vyper/issues/3581
        if isinstance(called, Identifier):
            if isinstance(called.value, FunctionContract):
                rets = called.value.returns
                # Default arguments are not represented in the AST, so we recover them as well.

                if called.value._default_args_as_expressions and len(arguments) < len(
                    called.value.parameters
                ):
                    arguments.extend(
                        [
                            parse_expression(x, caller_context)
                            for x in called.value._default_args_as_expressions
                        ]
                    )

            elif isinstance(called.value, SolidityFunction):
                rets = called.value.return_type

            elif isinstance(called.value, Contract):
                # Type conversions are not explicitly represented in the AST e.g. converting address to contract/ interface,
                # so we infer that a type conversion is occurring if `called` is a `Contract` type. https://github.com/vyperlang/vyper/issues/3580
                type_to = parse_type(expression.func, caller_context)
                parsed_expr = TypeConversion(arguments[0], type_to)
                parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
                return parsed_expr

        elif isinstance(called, MemberAccess) and called.type is not None:
            # (recover_type_2) Propagate the type collected to the `CallExpression`
            # see recover_type_1
            rets = [called]

        type_str = vars_to_typestr(rets)
        parsed_expr = CallExpression(called, arguments, type_str)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, Attribute):
        member_name = expression.attr
        if isinstance(expression.value, Name):
            # TODO this is ambiguous because it could be a state variable or a call to balance https://github.com/vyperlang/vyper/issues/3582
            if expression.value.id == "self" and member_name != "balance":
                var = find_variable(member_name, caller_context, is_self=True)
                parsed_expr = SelfIdentifier(var)
                parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
                if parsed_expr.source_mapping is not None:
                    var.references.append(parsed_expr.source_mapping)
                return parsed_expr

            expr = parse_expression(expression.value, caller_context)
            # TODO this is ambiguous because it could be a type conversion of an interface or a member access
            # see https://github.com/vyperlang/vyper/issues/3580 and ttps://github.com/vyperlang/vyper/issues/3582
            if expression.attr == "address":
                parsed_expr = TypeConversion(expr, ElementaryType("address"))
                parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
                return parsed_expr

            member_access = MemberAccess(member_name, None, expr)

            if str(member_access) in SOLIDITY_VARIABLES_COMPOSED:
                parsed_expr = Identifier(SolidityVariableComposed(str(member_access)))
                parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
                return parsed_expr

        else:
            expr = parse_expression(expression.value, caller_context)
            member_name_ret_type = None
            # (recover_type_1) This may be a call to an interface and we don't have the return types,
            # so we see if there's a function identifier with `member_name` and propagate the type to
            # its enclosing `CallExpression`. https://github.com/vyperlang/vyper/issues/3581
            if (
                isinstance(expr, Identifier)
                and isinstance(expr.value, StateVariable)
                and isinstance(expr.value.type, UserDefinedType)
                and isinstance(expr.value.type.type, Contract)
            ):
                # If we access a member of an interface, needs to be interface instead of self namespace
                var = find_variable(member_name, expr.value.type.type)
                if isinstance(var, FunctionContract):
                    rets = var.returns
                    member_name_ret_type = vars_to_typestr(rets)

            if (
                isinstance(expr, TypeConversion)
                and isinstance(expr.type, UserDefinedType)
                and isinstance(expr.type.type, Contract)
            ):
                # If we access a member of an interface, needs to be interface instead of self namespace
                var = find_variable(member_name, expr.type.type)
                if isinstance(var, FunctionContract):
                    rets = var.returns
                    member_name_ret_type = vars_to_typestr(rets)

            member_access = MemberAccess(member_name, member_name_ret_type, expr)

        member_access.set_offset(expression.src, caller_context.compilation_unit)
        return member_access

    if isinstance(expression, Name):
        var = find_variable(expression.id, caller_context)
        parsed_expr = Identifier(var)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, Assign):
        lhs = parse_expression(expression.target, caller_context)
        rhs = parse_expression(expression.value, caller_context)
        parsed_expr = AssignmentOperation(lhs, rhs, AssignmentOperationType.ASSIGN, None)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, AugAssign):
        lhs = parse_expression(expression.target, caller_context)
        rhs = parse_expression(expression.value, caller_context)

        op = AssignmentOperationType.get_type(expression.op)
        parsed_expr = AssignmentOperation(lhs, rhs, op, None)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, (Tuple, VyList)):
        tuple_vars: list[Expression | None] = [
            parse_expression(x, caller_context) for x in expression.elements
        ]
        parsed_expr = TupleExpression(tuple_vars)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, UnaryOp):
        operand = parse_expression(expression.operand, caller_context)
        op = UnaryOperationType.get_type(
            expression.op, isprefix=True
        )  # TODO does vyper have postfix?

        parsed_expr = UnaryOperation(operand, op)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, Compare):
        lhs = parse_expression(expression.left, caller_context)

        # We assume left operand in membership comparison cannot be Array type
        if expression.op in ["In", "NotIn"]:
            # If we see a membership operator e.g. x in [foo(), bar()], we convert it to logical operations
            # like (x == foo() || x == bar()) or (x != foo() && x != bar()) for "not in"
            # TODO consider rewriting as if-else to accurately represent the precedence of potential side-effects

            conditions: deque[Expression] = deque()
            rhs = parse_expression(expression.right, caller_context)
            rhs_array_type: ArrayType | None = None
            if (
                isinstance(rhs, Identifier)
                and isinstance(rhs.value, Variable)
                and isinstance(rhs.value.type, ArrayType)
            ):
                rhs_array_type = rhs.value.type
                assert rhs_array_type.is_fixed_array, (
                    "Dynamic arrays are not supported in comparison operators"
                )
            if isinstance(rhs, TupleExpression) or rhs_array_type is not None:
                elems: list[Expression]
                if isinstance(rhs, TupleExpression):
                    elems = []
                    for e in rhs.expressions:
                        assert e is not None, "Vyper tuples have no empty components"
                        elems.append(e)
                else:
                    assert rhs_array_type is not None
                    length_value = rhs_array_type.length_value
                    assert length_value is not None, "fixed arrays have a length"
                    elems = [
                        IndexAccess(rhs, Literal(str(i), ElementaryType("uint256")))
                        for i in range(int(length_value.value))
                    ]
                inner_op = (
                    BinaryOperationType.get_type("!=")
                    if expression.op == "NotIn"
                    else BinaryOperationType.get_type("==")
                )
                for elem_expr in elems:
                    if rhs.source_mapping is not None:
                        elem_expr.set_offset(rhs.source_mapping, caller_context.compilation_unit)
                    parsed_expr = BinaryOperation(lhs, elem_expr, inner_op)
                    if lhs.source_mapping is not None:
                        parsed_expr.set_offset(lhs.source_mapping, caller_context.compilation_unit)
                    conditions.append(parsed_expr)

                outer_op = (
                    BinaryOperationType.get_type("&&")
                    if expression.op == "NotIn"
                    else BinaryOperationType.get_type("||")
                )
                while len(conditions) > 1:
                    lhs = conditions.pop()
                    rhs = conditions.pop()

                    conditions.appendleft(BinaryOperation(lhs, rhs, outer_op))

                return conditions.pop()

            # enum type membership check https://docs.vyperlang.org/en/stable/types.html?h#id18
            is_member_op = (
                BinaryOperationType.get_type("==")
                if expression.op == "NotIn"
                else BinaryOperationType.get_type("!=")
            )
            # If all bits are cleared, then the lhs is not a member of the enum
            # This allows representing membership in multiple enum members
            # For example, if enum Foo has members A (1), B (2), and C (4), then
            # (x in [Foo.A, Foo.B]) is equivalent to (x & (Foo.A | Foo.B) != 0),
            # where (Foo.A | Foo.B) evaluates to 3.
            # Thus, when x is 3, (x & (Foo.A | Foo.B) != 0) is true.
            enum_bit_mask = BinaryOperation(
                TypeConversion(lhs, ElementaryType("uint256")),
                TypeConversion(rhs, ElementaryType("uint256")),
                BinaryOperationType.get_type("&"),
            )
            membership_check = BinaryOperation(
                enum_bit_mask, Literal("0", ElementaryType("uint256")), is_member_op
            )
            if lhs.source_mapping is not None:
                membership_check.set_offset(lhs.source_mapping, caller_context.compilation_unit)
            return membership_check

        # a regular logical operator
        rhs = parse_expression(expression.right, caller_context)
        op = BinaryOperationType.get_type(expression.op)

        parsed_expr = BinaryOperation(lhs, rhs, op)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, BinOp):
        lhs = parse_expression(expression.left, caller_context)
        rhs = parse_expression(expression.right, caller_context)

        op = BinaryOperationType.get_type(expression.op)
        parsed_expr = BinaryOperation(lhs, rhs, op)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, Assert):
        # Treat assert the same as a Solidity `require`.
        # TODO rename from `SolidityFunction` to `Builtin`?
        type_str = "tuple()"
        if expression.msg is None:
            func = SolidityFunction("require(bool)")
            args = [parse_expression(expression.test, caller_context)]
        else:
            func = SolidityFunction("require(bool,string)")
            args = [
                parse_expression(expression.test, caller_context),
                parse_expression(expression.msg, caller_context),
            ]

        parsed_expr = CallExpression(Identifier(func), args, type_str)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, Subscript):
        if not isinstance(expression.slice, Index):
            raise ParsingError(f"Subscript not supported {expression}")
        left_expression = parse_expression(expression.value, caller_context)
        right_expression = parse_expression(expression.slice.value, caller_context)
        parsed_expr = IndexAccess(left_expression, right_expression)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, BoolOp):
        lhs = parse_expression(expression.values[0], caller_context)
        rhs = parse_expression(expression.values[1], caller_context)

        op = BinaryOperationType.get_type(expression.op)
        parsed_expr = BinaryOperation(lhs, rhs, op)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    if isinstance(expression, Raise):
        type_str = "tuple()"
        func = (
            SolidityFunction("revert()")
            if expression.exc is None
            else SolidityFunction("revert(string)")
        )
        args = [] if expression.exc is None else [parse_expression(expression.exc, caller_context)]

        parsed_expr = CallExpression(Identifier(func), args, type_str)
        parsed_expr.set_offset(expression.src, caller_context.compilation_unit)
        return parsed_expr

    raise ParsingError(f"Expression not parsed {expression}")
