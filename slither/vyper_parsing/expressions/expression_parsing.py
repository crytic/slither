"""
Lowering of Vyper expressions to Slither expressions.

Types come from the annotations of the Vyper compiler (``ASTNode.vy_type``), and names are
resolved through the declarations the compiler attached to them.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from slither.core.declarations.contract import Contract
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.enum import Enum
from slither.core.declarations.event import Event
from slither.core.declarations.solidity_variables import (
    SOLIDITY_FUNCTIONS,
    SOLIDITY_VARIABLES_COMPOSED,
    SolidityFunction,
    SolidityVariable,
    SolidityVariableComposed,
)
from slither.core.declarations.structure import Structure
from slither.core.expressions.binary_operation import BinaryOperation, BinaryOperationType
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.conditional_expression import ConditionalExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.expressions.index_access import IndexAccess
from slither.core.expressions.literal import Literal
from slither.core.expressions.member_access import MemberAccess
from slither.core.expressions.self_identifier import SelfIdentifier
from slither.core.expressions.tuple_expression import TupleExpression
from slither.core.expressions.type_conversion import TypeConversion
from slither.core.expressions.unary_operation import UnaryOperation, UnaryOperationType
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.solc_parsing.exceptions import ParsingError
from slither.vyper_parsing.ast.types import (
    ASTNode,
    Attribute,
    BinOp,
    BoolOp,
    Bytes,
    Call,
    Compare,
    Decimal,
    ExtCall,
    Hex,
    IfExp,
    Int,
    Name,
    NameConstant,
    Str,
    Subscript,
    Tuple,
    UnaryOp,
    VyList,
)
from slither.vyper_parsing.expressions.context import ExpressionContext
from slither.vyper_parsing.type_parsing import (
    DECIMAL_TYPE,
    is_tuple_structure,
    type_from_vy,
    user_type,
)

if TYPE_CHECKING:
    from slither.vyper_parsing.declarations.contract import ContractVyper

_ENVIRONMENT = ("msg", "block", "tx", "chain")

UINT256 = ElementaryType("uint256")


def uint_literal(value: int) -> Literal:
    return Literal(str(value), ElementaryType("uint256"))


def value_type(node: ASTNode, ctx: ExpressionContext) -> Type | None:
    if node.vy_type is None:
        return None
    return type_from_vy(node.vy_type, ctx.module)


def builtin(name: str, return_types: list[Type] | None = None) -> Identifier:
    """Identifier of a Vyper builtin, typed with the return types the compiler inferred."""
    function = SolidityFunction(name)
    if return_types is not None:
        # Each identifier owns its SolidityFunction, so the types are local to this call
        function.return_type = return_types
    return Identifier(function)


def type_string(types: list[Type]) -> str:
    if not types:
        return "tuple()"
    if len(types) == 1:
        return str(types[0])
    return f"tuple({','.join(str(t) for t in types)})"


# region Literals


def _parse_int(node: Int, ctx: ExpressionContext) -> Expression:
    return Literal(str(node.value), value_type(node, ctx) or UINT256)


def _parse_decimal(node: Decimal, _ctx: ExpressionContext) -> Expression:
    return Literal(node.value, ElementaryType(DECIMAL_TYPE))


def _parse_hex(node: Hex, ctx: ExpressionContext) -> Expression:
    return Literal(node.value, value_type(node, ctx) or ElementaryType("address"))


def _parse_str(node: Str, _ctx: ExpressionContext) -> Expression:
    return Literal(node.value, ElementaryType("string"))


def _parse_bytes(node: Bytes, _ctx: ExpressionContext) -> Expression:
    return Literal(node.value, ElementaryType("bytes"))


def _parse_name_constant(node: NameConstant, _ctx: ExpressionContext) -> Expression:
    return Literal("true" if node.value else "false", ElementaryType("bool"))


# endregion
# region Names


TypeDeclaration = Structure | Enum | Contract | Event | CustomError


def type_declaration(node: ASTNode, ctx: ExpressionContext) -> TypeDeclaration | None:
    """Declaration denoted by a type expression such as ``Point``, ``IERC20`` or ``lib.Point``."""
    if node.vy_type is not None and node.vy_type.decl is not None:
        declared = ctx.module.unit.declaration(node.vy_type.decl)
        if isinstance(declared, (Contract, Event)):
            return declared
    module: ContractVyper | None = None
    name = ""
    if isinstance(node, Name):
        module, name = ctx.module, node.id
    elif isinstance(node, Attribute) and isinstance(node.value, Name):
        module, name = ctx.module.find_module(node.value.id), node.attr
    return _find_type_declaration(module, name) if module is not None else None


def _find_type_declaration(module: ContractVyper, name: str) -> TypeDeclaration | None:
    return module.find_type(name) or module.find_event(name) or module.find_error(name)


def _module_variable(name: str, node: Name | Attribute, ctx: ExpressionContext) -> StateVariable:
    if node.decl is not None:
        declared = ctx.module.unit.declaration(node.decl)
        if isinstance(declared, StateVariable):
            return declared
    found = ctx.module.find_state_variable(name)
    if found is None:
        raise ParsingError(f"Variable not found: {name} in {ctx.module.underlying_contract.name}")
    return found


def _parse_name(node: Name, ctx: ExpressionContext) -> Expression:
    local = ctx.find_local(node.id, node.decl)
    if local is not None:
        return Identifier(local)
    if node.id == "self":
        return Identifier(SolidityVariable("self"))
    if ctx.module.find_state_variable(node.id) is not None or node.decl is not None:
        return Identifier(_module_variable(node.id, node, ctx))
    declaration = type_declaration(node, ctx)
    if declaration is not None:
        return Identifier(declaration)
    if f"{node.id}()" in SOLIDITY_FUNCTIONS:
        return builtin(f"{node.id}()")
    raise ParsingError(f"Name not found: {node.id} in {ctx.module.underlying_contract.name}")


def _flag_member(node: Attribute, ctx: ExpressionContext) -> Expression | None:
    """``Flag.MEMBER`` is the constant 2**index, of the flag type."""
    if node.vy_type is None or node.vy_type.typeclass != "flag":
        return None
    declaration = type_declaration(node.value, ctx)
    if not isinstance(declaration, Enum) or node.attr not in declaration.values:
        return None
    value = 1 << declaration.values.index(node.attr)
    return TypeConversion(uint_literal(value), user_type(declaration))


def _attribute_of_name(node: Attribute, base: Name, ctx: ExpressionContext) -> Expression | None:
    """``self.x``, ``msg.sender`` and ``lib.x``, unless base is a local variable."""
    if ctx.find_local(base.id, base.decl) is not None:
        return None
    if base.id == "self":
        if node.attr == "balance":
            return Identifier(SolidityVariableComposed("self.balance"))
        return SelfIdentifier(_module_variable(node.attr, node, ctx))
    if base.id in _ENVIRONMENT:
        return _environment_variable(node, f"{base.id}.{node.attr}", ctx)
    module = ctx.module.find_module(base.id)
    variable = module.find_state_variable(node.attr) if module is not None else None
    return Identifier(variable) if variable is not None else None


def _environment_variable(node: Attribute, name: str, ctx: ExpressionContext) -> Expression:
    if name not in SOLIDITY_VARIABLES_COMPOSED:
        raise ParsingError(f"Unsupported environment variable {name}")
    variable = Identifier(SolidityVariableComposed(name))
    vyper_type = value_type(node, ctx)
    if vyper_type is not None and str(vyper_type) != SOLIDITY_VARIABLES_COMPOSED[name]:
        # Same name, different type than Solidity's (block.prevrandao is a bytes32)
        variable.set_offset(node.src, ctx.compilation_unit)
        return TypeConversion(variable, vyper_type)
    return variable


_ADDRESS_MEMBERS = {"balance": "uint256", "code": "bytes", "codehash": "bytes32"}


def _address_member(attr: str, receiver: Expression) -> Expression | None:
    """``x.balance``, ``x.code``, ``x.codehash``, ``x.codesize`` and ``x.is_contract``."""
    if attr in _ADDRESS_MEMBERS:
        return_type = _ADDRESS_MEMBERS[attr]
        return CallExpression(builtin(f"{attr}(address)"), [receiver], return_type)
    if attr in ("codesize", "is_contract"):
        code = CallExpression(builtin("code(address)"), [receiver], "bytes")
        code_size = MemberAccess("length", "uint256", code)
        if attr == "codesize":
            return code_size
        return BinaryOperation(code_size, uint_literal(0), BinaryOperationType.GREATER)
    return None


def _parse_attribute(node: Attribute, ctx: ExpressionContext) -> Expression:
    if isinstance(node.value, Name):
        found = _attribute_of_name(node, node.value, ctx)
        if found is not None:
            return found
    flag = _flag_member(node, ctx)
    if flag is not None:
        return flag
    receiver = parse_expression(node.value, ctx)
    lowered = _builtin_member(node, receiver)
    if lowered is not None:
        return lowered
    member_type = value_type(node, ctx)
    return MemberAccess(node.attr, str(member_type) if member_type else "", receiver)


def _builtin_member(node: Attribute, receiver: Expression) -> Expression | None:
    """``interface.address`` and the members of an address."""
    base_type = node.value.vy_type
    if base_type is None:
        return None
    if node.attr == "address" and base_type.typeclass == "interface":
        return TypeConversion(receiver, ElementaryType("address"))
    if base_type.name == "address":
        return _address_member(node.attr, receiver)
    return None


def _parse_subscript(node: Subscript, ctx: ExpressionContext) -> Expression:
    base = parse_expression(node.value, ctx)
    base_variable = base.value if isinstance(base, Identifier) else None
    base_type = base_variable.type if isinstance(base_variable, Variable) else None
    if isinstance(base_type, UserDefinedType) and is_tuple_structure(base_type.type):
        if not isinstance(node.slice, Int):
            raise ParsingError(f"Tuple index must be a literal at {node.src}")
        field = base_type.type.elems_ordered[node.slice.value]
        return MemberAccess(f"_{node.slice.value}", str(field.type), base)
    return IndexAccess(base, parse_expression(node.slice, ctx))


def _parse_tuple(node: Tuple, ctx: ExpressionContext) -> Expression:
    return TupleExpression([parse_expression(x, ctx) for x in node.elements])


def _parse_list(node: VyList, ctx: ExpressionContext) -> Expression:
    list_type = value_type(node, ctx)
    if not isinstance(list_type, ArrayType):
        raise ParsingError(f"List of type {list_type} at {node.src}")
    return TupleExpression([_list_element(x, ctx) for x in node.elements], list_type)


def _list_element(node: ASTNode, ctx: ExpressionContext) -> Expression:
    """An empty list in a list (``[[], [1]]``) is lowered to ``empty(T)``, a value of its type."""
    if not isinstance(node, VyList) or node.elements:
        return parse_expression(node, ctx)
    list_type = value_type(node, ctx)
    if list_type is None:
        raise ParsingError(f"Unknown type of the empty list at {node.src}")
    empty = CallExpression(builtin("empty()", [list_type]), [], str(list_type))
    empty.set_offset(node.src, ctx.compilation_unit)
    return empty


# endregion
# region Operators


def _parse_unary(node: UnaryOp, ctx: ExpressionContext) -> Expression:
    operand = parse_expression(node.operand, ctx)
    return UnaryOperation(operand, UnaryOperationType.get_type(node.op, isprefix=True))


def _parse_binary(node: BinOp, ctx: ExpressionContext) -> Expression:
    lhs = parse_expression(node.left, ctx)
    rhs = parse_expression(node.right, ctx)
    return BinaryOperation(lhs, rhs, BinaryOperationType.get_type(node.op))


# Builtins that neither revert nor have side effects
_SAFE_BUILTINS = (
    "empty",
    "len",
    "min",
    "max",
    "min_value",
    "max_value",
    "epsilon",
    "keccak256",
    "sha256",
    "concat",
    "method_id",
    "abi_encode",
    "unsafe_add",
    "unsafe_sub",
    "unsafe_mul",
    "unsafe_div",
)


def _call_cannot_revert(node: Call) -> bool:
    if not isinstance(node.func, Name) or node.func.id not in _SAFE_BUILTINS:
        return False
    # Type arguments (``empty(uint256)``) are names
    return all(cannot_revert(a) for a in node.args)


def _subscript_cannot_revert(node: Subscript) -> bool:
    # Reading a HashMap never reverts, indexing an array past its length does
    is_mapping = node.value.vy_type is not None and node.value.vy_type.typeclass == "hashmap"
    return is_mapping and cannot_revert(node.value) and cannot_revert(node.slice)


_CANNOT_REVERT: dict[type[ASTNode], Callable[[Any], bool]] = {
    Name: lambda _: True,
    Int: lambda _: True,
    NameConstant: lambda _: True,
    Str: lambda _: True,
    Hex: lambda _: True,
    Bytes: lambda _: True,
    Decimal: lambda _: True,
    Attribute: lambda n: cannot_revert(n.value),
    Compare: lambda n: n.op not in ("in", "not in")
    and cannot_revert(n.left)
    and cannot_revert(n.right),
    BoolOp: lambda n: all(cannot_revert(x) for x in n.values),
    UnaryOp: lambda n: n.op == "!" and cannot_revert(n.operand),
    Subscript: _subscript_cannot_revert,
    Call: _call_cannot_revert,
}


def cannot_revert(node: ASTNode) -> bool:
    """True when evaluating node has no side effect and cannot revert."""
    predicate = _CANNOT_REVERT.get(type(node))
    return predicate is not None and predicate(node)


def _parse_bool_op(node: BoolOp, ctx: ExpressionContext) -> Expression:
    """
    ``and`` and ``or`` short-circuit: when the right operand can revert or has side effects,
    it is lowered to a conditional (split into branches), ``b if a else False`` for ``a and b``.
    """
    operands = [(parse_expression(v, ctx), cannot_revert(v), v.src) for v in node.values]
    return _short_circuit(operands, node.op == "&&", node.src, ctx)


def _short_circuit(
    operands: Sequence[tuple[Expression, bool, str]],
    is_and: bool,
    src: str,
    ctx: ExpressionContext,
) -> Expression:
    """Chain (expression, cannot revert, source) operands with && or ||, short-circuiting.

    Folded from the right (``a or (b or c)``): once an operand needs branches, the operands
    after it are only evaluated in the branch that needs them.
    """
    operator = BinaryOperationType.ANDAND if is_and else BinaryOperationType.OROR
    result, right_is_safe, _ = operands[-1]
    for left, left_is_safe, left_src in reversed(operands[:-1]):
        if right_is_safe:
            result = BinaryOperation(left, result, operator)
        else:
            constant = Literal(
                "false" if is_and else "true", ElementaryType("bool"), short_circuit=True
            )
            constant.set_offset(left_src, ctx.compilation_unit)
            then, otherwise = (result, constant) if is_and else (constant, result)
            result = ConditionalExpression(left, then, otherwise, short_circuit=True)
        result.set_offset(src, ctx.compilation_unit)
        right_is_safe = right_is_safe and left_is_safe
    return result


def _chain(conditions: list[Expression], operator: BinaryOperationType) -> Expression:
    result = conditions[0]
    for condition in conditions[1:]:
        result = BinaryOperation(result, condition, operator)
    return result


def _flag_membership(node: Compare, lhs: Expression, ctx: ExpressionContext) -> Expression:
    """``x in (F.A | F.B)`` checks that x shares a bit with the right side."""
    mask = BinaryOperation(
        TypeConversion(lhs, UINT256),
        TypeConversion(parse_expression(node.right, ctx), UINT256),
        BinaryOperationType.AND,
    )
    negated = node.op == "not in"
    comparison = BinaryOperationType.EQUAL if negated else BinaryOperationType.NOT_EQUAL
    return BinaryOperation(mask, uint_literal(0), comparison)


def _contains(container: Expression, value: Expression, negated: bool) -> Expression:
    """Membership test evaluating each side once (a chain of comparisons would not)."""
    contains = builtin("vyper.contains()", [ElementaryType("bool")])
    found: Expression = CallExpression(contains, [container, value], "bool")
    return UnaryOperation(found, UnaryOperationType.BANG) if negated else found


def _fixed_array_length(node: ASTNode, ctx: ExpressionContext) -> int | None:
    array_type = value_type(node, ctx)
    if isinstance(array_type, ArrayType) and array_type.is_fixed_array and array_type.length_value:
        return int(str(array_type.length_value))
    return None


def _literal_membership(
    node: Compare, elements: Tuple | VyList, lhs: Expression, ctx: ExpressionContext
) -> Expression:
    """Like ``x == a or x == b``, the elements after the first match are not evaluated."""
    negated = node.op == "not in"
    element_op = BinaryOperationType.NOT_EQUAL if negated else BinaryOperationType.EQUAL
    operands = [
        (BinaryOperation(lhs, parse_expression(x, ctx), element_op), cannot_revert(x), x.src)
        for x in elements.elements
    ]
    return _short_circuit(operands, negated, node.src, ctx)


def _fixed_array_membership(
    lhs: Expression, rhs: Expression, length: int, negated: bool
) -> Expression:
    """One comparison per element: each side is evaluated once per element."""
    element_op = BinaryOperationType.NOT_EQUAL if negated else BinaryOperationType.EQUAL
    chain_op = BinaryOperationType.ANDAND if negated else BinaryOperationType.OROR
    elements = [IndexAccess(rhs, uint_literal(i)) for i in range(length)]
    return _chain([BinaryOperation(lhs, e, element_op) for e in elements], chain_op)


def _membership(node: Compare, ctx: ExpressionContext) -> Expression:
    negated = node.op == "not in"
    lhs = parse_expression(node.left, ctx)
    right_type = node.right.vy_type
    if right_type is not None and right_type.typeclass == "flag":
        return _flag_membership(node, lhs, ctx)
    is_pure = cannot_revert(node.left)
    if isinstance(node.right, (Tuple, VyList)) and is_pure:
        return _literal_membership(node, node.right, lhs, ctx)
    rhs = parse_expression(node.right, ctx)
    length = _fixed_array_length(node.right, ctx)
    if length is not None and is_pure and cannot_revert(node.right):
        # Neither side may have side effects: they are evaluated once per element
        return _fixed_array_membership(lhs, rhs, length, negated)
    return _contains(rhs, lhs, negated)


def _parse_compare(node: Compare, ctx: ExpressionContext) -> Expression:
    if node.op in ("in", "not in"):
        return _membership(node, ctx)
    lhs = parse_expression(node.left, ctx)
    rhs = parse_expression(node.right, ctx)
    return BinaryOperation(lhs, rhs, BinaryOperationType.get_type(node.op))


def _parse_if_exp(node: IfExp, ctx: ExpressionContext) -> Expression:
    return ConditionalExpression(
        parse_expression(node.test, ctx),
        parse_expression(node.body, ctx),
        parse_expression(node.orelse, ctx),
    )


# endregion


def _parse_call(node: Call, ctx: ExpressionContext) -> Expression:
    from slither.vyper_parsing.expressions.calls import parse_call

    return parse_call(node, ctx)


def _parse_ext_call(node: ExtCall, ctx: ExpressionContext) -> Expression:
    from slither.vyper_parsing.expressions.calls import parse_external_call

    return parse_external_call(node, ctx)


_HANDLERS: dict[type[ASTNode], Callable[[Any, ExpressionContext], Expression]] = {
    Int: _parse_int,
    Decimal: _parse_decimal,
    Hex: _parse_hex,
    Str: _parse_str,
    Bytes: _parse_bytes,
    NameConstant: _parse_name_constant,
    Name: _parse_name,
    Attribute: _parse_attribute,
    Subscript: _parse_subscript,
    Tuple: _parse_tuple,
    VyList: _parse_list,
    UnaryOp: _parse_unary,
    BinOp: _parse_binary,
    BoolOp: _parse_bool_op,
    Compare: _parse_compare,
    IfExp: _parse_if_exp,
    Call: _parse_call,
    ExtCall: _parse_ext_call,
}


def parse_expression(node: ASTNode, ctx: ExpressionContext) -> Expression:
    handler = _HANDLERS.get(type(node))
    if handler is None:
        raise ParsingError(f"Unsupported Vyper expression {type(node).__name__} at {node.src}")
    expression = handler(node, ctx)
    expression.set_offset(node.src, ctx.compilation_unit)
    if isinstance(expression, Identifier):
        _add_reference(expression)
    return expression


def _add_reference(identifier: Identifier) -> None:
    value = identifier.value
    source = identifier.source_mapping
    if source is None or isinstance(value, (SolidityVariable, SolidityFunction)):
        return
    if isinstance(value, SourceMapping):
        value.references.append(source)
