"""
Lowering of Vyper calls: internal and external calls, type conversions, struct and event
constructors, and builtins.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TypeGuard

from slither.core.declarations.contract import Contract
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.enum import Enum
from slither.core.declarations.event import Event
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.structure import Structure
from slither.core.expressions.binary_operation import BinaryOperation, BinaryOperationType
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.expressions.literal import Literal
from slither.core.expressions.member_access import MemberAccess
from slither.core.expressions.self_identifier import SelfIdentifier
from slither.core.expressions.type_conversion import TypeConversion
from slither.core.solidity_types.elementary_type import ElementaryType, MaxValues, MinValues
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.core.variables.variable import Variable
from slither.solc_parsing.exceptions import ParsingError
from slither.utils.function import get_function_id
from slither.vyper_parsing.ast.types import (
    ASTNode,
    Attribute,
    Call,
    DeclRef,
    ExtCall,
    Int,
    Name,
    NameConstant,
    Str,
    Tuple,
)
from slither.vyper_parsing.expressions.context import ExpressionContext
from slither.vyper_parsing.expressions.expression_parsing import (
    TypeDeclaration,
    builtin,
    parse_expression,
    type_declaration,
    type_string,
    uint_literal,
    value_type,
)
from slither.vyper_parsing.type_parsing import constant_int, parse_annotation

_WEI_DENOMINATIONS = {
    "wei": 0,
    "kwei": 3,
    "babbage": 3,
    "mwei": 6,
    "lovelace": 6,
    "gwei": 9,
    "shannon": 9,
    "microether": 12,
    "szabo": 12,
    "milliether": 15,
    "finney": 15,
    "ether": 18,
    "kether": 21,
    "grand": 21,
    "mether": 24,
    "gether": 27,
    "tether": 30,
}

# Builtins lowered to a Solidity builtin (Vyper's blockhash reverts on a block out of range)
_SOLIDITY_EQUIVALENTS = {
    "keccak256": "keccak256(bytes)",
    "sha256": "sha256(bytes)",
    "ecrecover": "ecrecover(bytes32,uint8,bytes32,bytes32)",
    "blockhash": "blockhash(uint256)",
    "blobhash": "blobhash(uint256)",
    "selfdestruct": "selfdestruct(address)",
    "uint256_addmod": "addmod(uint256,uint256,uint256)",
    "uint256_mulmod": "mulmod(uint256,uint256,uint256)",
    "raw_revert": "raw_revert(bytes)",
}


def _call_types(node: ASTNode, ctx: ExpressionContext) -> list[Type]:
    """Types of the values a call returns, from the compiler's annotation."""
    if node.vy_type is None or node.vy_type.name == "(void)":
        return []
    found = value_type(node, ctx)
    return [found] if found is not None else []


def _arguments(
    node: Call, function: Function, ctx: ExpressionContext, callee_defaults: list[Expression]
) -> list[Expression]:
    """Arguments in parameter order: positional, then keywords, then default values."""
    arguments = [parse_expression(a, ctx) for a in node.args]
    parameters = function.parameters
    first_default = len(parameters) - len(callee_defaults)
    for index in range(len(arguments), len(parameters)):
        keyword = node.keyword(parameters[index].name or "")
        if keyword is not None:
            arguments.append(parse_expression(keyword, ctx))
        elif index >= first_default:
            arguments.append(callee_defaults[index - first_default])
        else:
            raise ParsingError(f"Missing argument {parameters[index].name} at {node.src}")
    return arguments


def _returns_string(function: Function) -> str:
    return type_string([r.type for r in function.returns if isinstance(r.type, Type)])


# region Internal and external calls


def _internal_function(func: Attribute, ctx: ExpressionContext) -> FunctionContract | None:
    """The function of ctx.contract called by ``self.f`` or ``module.f``."""
    decl = _declaration_ref(func)
    if decl is not None:
        return ctx.module.unit.function_in(ctx.contract, decl)
    if not isinstance(func.value, Name):
        return None
    return _internal_function_by_name(func.value.id, func.attr, ctx)


def _internal_function_by_name(
    receiver: str, name: str, ctx: ExpressionContext
) -> FunctionContract | None:
    """The function name of the module receiver (``self`` or an import alias)."""
    module = ctx.module if receiver == "self" else ctx.module.find_module(receiver)
    if module is None:
        return None
    declarer = module.underlying_contract
    return next(
        (f for f in ctx.contract.functions if f.name == name and f.contract_declarer == declarer),
        None,
    )


def _interface_function(func: Attribute, arity: int, ctx: ExpressionContext) -> Function | None:
    """The function, taking arity arguments, of the interface called by an external call."""
    decl = _declaration_ref(func)
    if decl is not None:
        return ctx.module.unit.declared_function(decl, arity=arity)
    receiver_type = value_type(func.value, ctx)
    interface = receiver_type.type if isinstance(receiver_type, UserDefinedType) else None
    if not isinstance(interface, Contract):
        return None
    return next((f for f in interface.functions if _takes(f, func.attr, arity)), None)


def _takes(function: Function, name: str, arity: int) -> bool:
    return function.name == name and len(function.parameters) == arity


def _declaration_ref(func: Attribute) -> DeclRef | None:
    """The definition of the called function, unless it is bundled with the compiler."""
    decl = func.vy_type.decl if func.vy_type is not None else None
    return decl if decl is not None and decl.source_id >= 0 else None


def _internal_call(node: Call, ctx: ExpressionContext) -> Expression:
    func = node.func
    assert isinstance(func, Attribute)
    unit = ctx.module.unit
    function = _internal_function(func, ctx)
    if function is None:
        raise ParsingError(f"Function {func.attr} not found at {node.src}")
    defaults = unit.default_arguments(function)
    arguments = _arguments(node, function, ctx, defaults)
    is_self = isinstance(func.value, Name) and func.value.id == "self"
    called = SelfIdentifier(function) if is_self else Identifier(function)
    called.set_offset(func.src, ctx.compilation_unit)
    return CallExpression(called, arguments, _returns_string(function))


def parse_external_call(node: ExtCall, ctx: ExpressionContext) -> Expression:
    call = node.call
    func = call.func
    if not isinstance(func, Attribute):
        raise ParsingError(f"Unsupported external call at {node.src}")
    # The selector is the one of the function taking as many arguments as given
    method = _interface_function(func, len(call.args), ctx)
    if method is None:
        raise ParsingError(f"Interface function {func.attr} not found at {node.src}")
    receiver = parse_expression(func.value, ctx)
    arguments = [parse_expression(a, ctx) for a in call.args]
    returns = _returns_string(method)
    called = MemberAccess(func.attr, returns, receiver)
    called.set_offset(func.src, ctx.compilation_unit)
    expression = CallExpression(called, arguments, returns)
    value = call.keyword("value")
    gas = call.keyword("gas")
    expression.call_value = parse_expression(value, ctx) if value is not None else None
    expression.call_gas = parse_expression(gas, ctx) if gas is not None else None
    skip = call.keyword("skip_contract_check")
    expression.skip_contract_check = _is_true(skip)
    default = call.keyword("default_return_value")
    if default is not None:
        expression.default_return_value = parse_expression(default, ctx)
    return expression


def _member_call(node: Call, ctx: ExpressionContext) -> Expression:
    """``array.append(x)`` and ``array.pop()``."""
    func = node.func
    assert isinstance(func, Attribute)
    receiver = parse_expression(func.value, ctx)
    returns = type_string(_call_types(node, ctx))
    called = MemberAccess(func.attr, returns, receiver)
    called.set_offset(func.src, ctx.compilation_unit)
    arguments = [parse_expression(a, ctx) for a in node.args]
    return CallExpression(called, arguments, returns)


# endregion
# region Type calls


def _ordered_by_names(
    node: Call, names: list[str], ctx: ExpressionContext, what: str
) -> list[Expression]:
    if node.args:
        return [parse_expression(a, ctx) for a in node.args]
    values: list[Expression] = []
    for name in names:
        keyword = node.keyword(name)
        if keyword is None:
            raise ParsingError(f"Missing {what} field {name} at {node.src}")
        values.append(parse_expression(keyword, ctx))
    return values


def _fields(declaration: Structure | Event | CustomError) -> tuple[list[str], str]:
    """Names of the fields a constructor call of declaration sets, and what declaration is."""
    if isinstance(declaration, Structure):
        return _names(declaration.elems_ordered), "struct"
    if isinstance(declaration, Event):
        return _names(declaration.elems), "event"
    # `raise E(...)`: lowered to a custom revert
    return _names(declaration.parameters), "error"


def _names(variables: Sequence[Variable]) -> list[str]:
    return [v.name for v in variables if v.name is not None]


def _type_call(node: Call, declaration: TypeDeclaration, ctx: ExpressionContext) -> Expression:
    if isinstance(declaration, Contract):
        if len(node.args) != 1:
            raise ParsingError(f"Interface conversion takes one argument at {node.src}")
        return TypeConversion(parse_expression(node.args[0], ctx), UserDefinedType(declaration))
    if isinstance(declaration, Enum):
        raise ParsingError(f"Unsupported call of {declaration.name} at {node.src}")
    names, what = _fields(declaration)
    values = _ordered_by_names(node, names, ctx, what)
    returns = str(UserDefinedType(declaration)) if isinstance(declaration, Structure) else "tuple()"
    return CallExpression(Identifier(declaration), values, returns)


# endregion
# region Builtins


def _type_argument(node: Call, index: int, ctx: ExpressionContext) -> Type:
    return parse_annotation(node.args[index], ctx.module)


def _builtin_convert(node: Call, ctx: ExpressionContext) -> Expression:
    """
    ``convert(x, T)``. Unlike a Solidity conversion, it reverts when x does not fit in T
    instead of truncating it: a ``TypeConversion`` in a Vyper function is checked.
    """
    target = _type_argument(node, 1, ctx)
    return TypeConversion(parse_expression(node.args[0], ctx), target)


def _builtin_empty(node: Call, ctx: ExpressionContext) -> Expression:
    """``empty(T)``: the zero value of T, a literal for integers, addresses and booleans."""
    target = _type_argument(node, 0, ctx)
    if isinstance(target, ElementaryType):
        if target.name == "bool":
            return Literal("false", target)
        if target.name == "address":
            return Literal("0x0000000000000000000000000000000000000000", target)
        if target.name.startswith(("int", "uint")):
            return Literal("0", target)
    return CallExpression(builtin("empty()", [target]), [], str(target))


def _builtin_bound(node: Call, ctx: ExpressionContext, use_max: bool) -> Expression:
    target = _type_argument(node, 0, ctx)
    name = "max_value()" if use_max else "min_value()"
    bounds = MaxValues if use_max else MinValues
    if isinstance(target, ElementaryType) and bounds.get(target.name) is not None:
        return Literal(str(bounds[target.name]), target)
    return CallExpression(builtin(name, [target]), [], str(target))


def _builtin_len(node: Call, ctx: ExpressionContext) -> Expression:
    return MemberAccess("length", "uint256", parse_expression(node.args[0], ctx))


def _builtin_send(node: Call, ctx: ExpressionContext) -> Expression:
    """``send`` reverts when the transfer fails, like Solidity's ``transfer``."""
    receiver = parse_expression(node.args[0], ctx)
    called = MemberAccess("transfer", "tuple()", receiver)
    called.set_offset(node.func.src, ctx.compilation_unit)
    return CallExpression(called, [parse_expression(node.args[1], ctx)], "tuple()")


def _builtin_as_wei_value(node: Call, ctx: ExpressionContext) -> Expression:
    unit_node = node.args[1]
    if not isinstance(unit_node, Str) or unit_node.value not in _WEI_DENOMINATIONS:
        raise ParsingError(f"Unknown denomination at {unit_node.src}")
    amount = parse_expression(node.args[0], ctx)
    exponent = uint_literal(_WEI_DENOMINATIONS[unit_node.value])
    factor = BinaryOperation(uint_literal(10), exponent, BinaryOperationType.POWER)
    factor.set_offset(unit_node.src, ctx.compilation_unit)
    return BinaryOperation(amount, factor, BinaryOperationType.MULTIPLICATION)


def _builtin_method_id(node: Call, ctx: ExpressionContext) -> Expression:
    signature = node.args[0]
    if not isinstance(signature, Str):
        raise ParsingError(f"method_id expects a literal signature at {node.src}")
    selector = f"0x{get_function_id(signature.value):08x}"
    returned = _call_types(node, ctx)
    return Literal(selector, returned[0] if returned else ElementaryType("bytes4"))


def _builtin_abi_encode(node: Call, ctx: ExpressionContext) -> Expression:
    arguments = [parse_expression(a, ctx) for a in node.args]
    method_id = node.keyword("method_id")
    if method_id is None:
        return CallExpression(builtin("abi.encode()"), arguments, "bytes")
    selector = parse_expression(method_id, ctx)
    return CallExpression(builtin("abi.encodeWithSelector()"), [selector, *arguments], "bytes")


def _builtin_abi_decode(node: Call, ctx: ExpressionContext) -> Expression:
    target = node.args[1]
    targets = (
        [parse_annotation(x, ctx.module) for x in target.elements]
        if isinstance(target, Tuple)
        else [parse_annotation(target, ctx.module)]
    )
    data = parse_expression(node.args[0], ctx)
    return CallExpression(builtin("abi.decode()", targets), [data], type_string(targets))


def _builtin_raw_call(node: Call, ctx: ExpressionContext) -> Expression:
    """
    ``raw_call`` is a low level call. Its value depends on its options: the returned data
    (``max_outsize``), and the success flag when it does not revert on failure.
    """
    return lower_raw_call(node, ctx, _raw_call_type(node))


def lower_raw_call(node: Call, ctx: ExpressionContext, returns: str) -> CallExpression:
    arguments = [parse_expression(a, ctx) for a in node.args]
    flavor = "delegatecall" if _is_true(node.keyword("is_delegate_call")) else "raw_call"
    if _is_true(node.keyword("is_static_call")):
        flavor = "staticcall"
    called = MemberAccess(flavor, returns, arguments[0])
    called.set_offset(node.func.src, ctx.compilation_unit)
    call = CallExpression(called, arguments[1:], returns)
    value = node.keyword("value")
    gas = node.keyword("gas")
    call.call_value = parse_expression(value, ctx) if value is not None else None
    call.call_gas = parse_expression(gas, ctx) if gas is not None else None
    outsize = node.keyword("max_outsize")
    if outsize is not None:
        call.max_outsize = constant_int(outsize, ctx.module)
    call.set_offset(node.src, ctx.compilation_unit)
    return call


def raw_call_reverts_on_failure(node: Call) -> bool:
    revert = node.keyword("revert_on_failure")
    return revert is None or _is_true(revert)


def _raw_call_type(node: Call) -> str:
    outsize = node.keyword("max_outsize")
    returns_data = outsize is not None and not (isinstance(outsize, Int) and outsize.value == 0)
    if raw_call_reverts_on_failure(node):
        return "bytes" if returns_data else "tuple()"
    return "tuple(bool,bytes)" if returns_data else "bool"


def _is_true(node: ASTNode | None) -> bool:
    return isinstance(node, NameConstant) and node.value


# The builtins that create a contract, which take value= and salt=
_CREATION_BUILTINS = {
    "raw_create",
    "create_copy_of",
    "create_minimal_proxy_to",
    "create_from_blueprint",
}


def _builtin_generic(node: Call, ctx: ExpressionContext, name: str) -> Expression:
    returned = _call_types(node, ctx)
    arguments = [parse_expression(a, ctx) for a in node.args]
    call = CallExpression(builtin(name, returned), arguments, type_string(returned))
    if name.removesuffix("()") in _CREATION_BUILTINS:
        value = node.keyword("value")
        salt = node.keyword("salt")
        call.call_value = parse_expression(value, ctx) if value is not None else None
        call.call_salt = parse_expression(salt, ctx) if salt is not None else None
        call.revert_on_failure = raw_call_reverts_on_failure(node)
    return call


_BUILTINS: dict[str, Callable[[Call, ExpressionContext], Expression]] = {
    "convert": _builtin_convert,
    "empty": _builtin_empty,
    "max_value": lambda n, c: _builtin_bound(n, c, use_max=True),
    "min_value": lambda n, c: _builtin_bound(n, c, use_max=False),
    "len": _builtin_len,
    "send": _builtin_send,
    "as_wei_value": _builtin_as_wei_value,
    "method_id": _builtin_method_id,
    "abi_encode": _builtin_abi_encode,
    "_abi_encode": _builtin_abi_encode,
    "abi_decode": _builtin_abi_decode,
    "_abi_decode": _builtin_abi_decode,
    "raw_call": _builtin_raw_call,
}


def _builtin_call(name: str, node: Call, ctx: ExpressionContext) -> Expression:
    handler = _BUILTINS.get(name)
    if handler is not None:
        return handler(node, ctx)
    if name in _SOLIDITY_EQUIVALENTS:
        return _builtin_generic(node, ctx, _SOLIDITY_EQUIVALENTS[name])
    return _builtin_generic(node, ctx, f"{name}()")


# endregion


def _is_builtin(func: ASTNode, ctx: ExpressionContext) -> TypeGuard[Name]:
    """True when func names a builtin: not a local variable, a type, an event or an error."""
    if not isinstance(func, Name):
        return False
    if func.vy_type is not None and func.vy_type.typeclass != "builtin_function":
        return False
    return ctx.find_local(func.id, func.decl) is None and type_declaration(func, ctx) is None


def parse_call(node: Call, ctx: ExpressionContext) -> Expression:
    func = node.func
    func_type = func.vy_type
    if _is_builtin(func, ctx):
        return _builtin_call(func.id, node, ctx)
    if func_type is not None and func_type.typeclass == "contract_function":
        return _internal_call(node, ctx)
    if func_type is not None and func_type.typeclass == "member_function":
        return _member_call(node, ctx)
    declaration = type_declaration(func, ctx)
    if declaration is not None:
        return _type_call(node, declaration, ctx)
    raise ParsingError(f"Unsupported call at {node.src}")
