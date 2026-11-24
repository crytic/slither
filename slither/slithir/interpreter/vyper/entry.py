"""Entry points of Vyper contracts.

The ABI the compiler emits lists the external functions of the contract, including the ones it
exports from modules and one function per number of arguments of a function with default
arguments. The arguments left out of the calldata take their default value. Vyper checks the
calldata: a DynArray longer than its bound or a value that is not a flag reverts.

Every function decorated with @nonreentrant takes the single lock of the contract (a view
function only checks it): a call that finds it taken reverts.
"""

import re
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from eth_abi.exceptions import DecodingError
from eth_utils.crypto import keccak

from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.expressions.literal import Literal
from slither.core.expressions.unary_operation import UnaryOperation, UnaryOperationType
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.slithir.interpreter.abi import abi_decode, abi_encode
from slither.slithir.interpreter.conversions import coerce
from slither.slithir.interpreter.errors import Revert, Unsupported
from slither.slithir.interpreter.frame import Frame
from slither.slithir.interpreter.machine import ContractInstance, Message, World
from slither.slithir.interpreter.types import (
    flag_limit,
    is_address,
    is_bool,
    is_flag,
    struct_members,
    struct_of,
    type_of,
    unalias,
)
from slither.slithir.interpreter.values import (
    ArrayValue,
    BytesValue,
    StructValue,
    Value,
    default_value,
)
from slither.utils.integer_conversion import convert_string_to_int

if TYPE_CHECKING:
    from slither.slithir.interpreter.interpreter import Interpreter

# The modifier the Vyper frontend gives to @nonreentrant functions
LOCK = "nonreentrant"

AbiItem = dict[str, object]


@dataclass(frozen=True)
class VyperEntry:
    """A function of the ABI: its definition and the number of arguments in the calldata."""

    target: Function | StateVariable
    arity: int


def contract_abi(contract: Contract) -> list[AbiItem]:
    unit = contract.compilation_unit.crytic_compile_compilation_unit
    for source_unit in unit.source_units.values():
        if contract.name in source_unit.contracts_names:
            return list(source_unit.abis.get(contract.name, []))
    return []


def _abi_type(parameter: object) -> str:
    """The canonical type of an ABI parameter (tuples spelled out)."""
    if not isinstance(parameter, dict):
        raise Unsupported(f"malformed ABI parameter {parameter!r}")
    parameter = cast("AbiItem", parameter)
    kind = str(parameter["type"])
    if not kind.startswith("tuple"):
        return kind
    components = parameter.get("components", [])
    assert isinstance(components, list)
    return "(" + ",".join(_abi_type(c) for c in components) + ")" + kind[len("tuple") :]


def _inputs(item: AbiItem) -> list[object]:
    inputs = item.get("inputs", [])
    return list(inputs) if isinstance(inputs, list) else []


def _selector(item: AbiItem) -> bytes:
    types = ",".join(_abi_type(p) for p in _inputs(item))
    return keccak(text=f"{item['name']}({types})")[:4]


def default_count(function: Function) -> int:
    return len(function._default_args_as_expressions)


def _function_for(contract: Contract, name: str, arity: int) -> Function | None:
    for function in contract.functions:
        if function.name != name or function.visibility != "external":
            continue
        if function.is_constructor or not function.is_implemented:
            continue
        required = len(function.parameters) - default_count(function)
        if required <= arity <= len(function.parameters):
            return function
    return None


def _getter_for(contract: Contract, name: str) -> StateVariable | None:
    return next(
        (v for v in contract.state_variables if v.name == name and v.visibility == "public"), None
    )


def entry_points(contract: Contract) -> dict[bytes, VyperEntry]:
    entries: dict[bytes, VyperEntry] = {}
    for item in contract_abi(contract):
        if item.get("type") != "function":
            continue
        name = str(item["name"])
        arity = len(_inputs(item))
        target: Function | StateVariable | None = _function_for(contract, name, arity)
        if target is None:
            target = _getter_for(contract, name)
        if target is None:
            raise Unsupported(f"no definition of the ABI function {name} of {contract.name}")
        entries[_selector(item)] = VyperEntry(target, arity)
    return entries


def entry_types(entry: VyperEntry) -> list[Type]:
    """The types of the calldata arguments of an entry point."""
    from slither.slithir.interpreter.interpreter import getter_types

    if isinstance(entry.target, StateVariable):
        return getter_types(entry.target)[0]
    return [type_of(p) for p in entry.target.parameters[: entry.arity]]


# Calldata --------------------------------------------------------------------------------------


def validate_argument(value: Value, t: Type) -> None:
    """Revert like Vyper on calldata values that the ABI decoder accepts but Vyper does not."""
    t = unalias(t)
    if is_flag(t) and isinstance(value, int) and not 0 <= value < flag_limit(t):
        raise Revert(b"", "not a flag value")
    if isinstance(t, ArrayType) and isinstance(value, ArrayValue):
        if isinstance(t, BoundedArrayType) and len(value.items) > t.max_length:
            raise Revert(b"", "DynArray longer than its bound")
        for item in value.items:
            validate_argument(item, t.type)
    struct = struct_of(t)
    if struct is not None and isinstance(value, StructValue):
        for name, member_type in struct_members(struct):
            validate_argument(value.fields[name], member_type)


_BOUNDED_BYTES = re.compile(r"^\s*\w+\s*:\s*(?:String|Bytes)\[(\d+)\]")
# The key of each HashMap of a declaration, with its bound when it is Bytes[N] or String[N]
_MAPPING_KEY = re.compile(r"HashMap\[\s*(?:(?:String|Bytes)\[(\d+)\])?")


def _check_bound(name: str | None, value: Value, bound: int | None) -> None:
    if bound is not None and isinstance(value, BytesValue) and len(value.data) > bound:
        raise Revert(b"", f"{name} is longer than its bound")


def _check_declared_bound(param: LocalVariable, value: Value) -> None:
    """Bytes[N] and String[N] arguments longer than N revert.

    Slither's types do not keep N: it is read from the declaration of the parameter.
    """
    source = param.source_mapping
    match = _BOUNDED_BYTES.match(source.content) if source is not None else None
    _check_bound(param.name, value, int(match.group(1)) if match is not None else None)


def _check_getter_arguments(var: StateVariable, args: list[Value], types: list[Type]) -> None:
    """The getter of `var` checks its arguments like a function: keys first, then indices.

    HashMaps only nest in the values of HashMaps, so the keys of the declaration come in the
    order of the arguments.
    """
    source = var.source_mapping
    keys = _MAPPING_KEY.findall(source.content) if source is not None else []
    bounds = [int(bound) if bound else None for bound in keys]
    for index, (value, t) in enumerate(zip(args, types, strict=True)):
        validate_argument(value, t)
        _check_bound(var.name, value, bounds[index] if index < len(bounds) else None)


def _decode(data: bytes, types: list[Type]) -> list[Value]:
    """The calldata arguments; Vyper's ABI decoder reverts on malformed calldata."""
    try:
        return abi_decode(data, types)
    except DecodingError as error:
        raise Revert(b"", f"invalid calldata: {error}") from error


def _literal(literal: Literal, t: Type) -> Value:
    text = str(literal.value)
    if is_bool(t):
        return text in ("True", "true")
    if is_address(t) or text.startswith("0x"):
        return coerce(int(text, 16), t)
    try:
        return coerce(convert_string_to_int(text), t)
    except ValueError:
        return coerce(text.encode(), t)


def default_argument(interp: "Interpreter", frame: Frame, expression: Expression, t: Type) -> Value:
    """The value of a default argument: a literal, a constant or an environment variable."""
    from slither.slithir.interpreter.operations import environment

    if isinstance(expression, Literal):
        return _literal(expression, t)
    if isinstance(expression, UnaryOperation) and expression.type is UnaryOperationType.MINUS_PRE:
        value = default_argument(interp, frame, expression.expression, t)
        if isinstance(value, int):
            return -value
    if isinstance(expression, Identifier):
        value = expression.value
        if isinstance(value, StateVariable) and value.is_constant:
            return coerce(interp.constant_of(frame.instance, frame.message, value), t)
        if isinstance(value, SolidityVariable):
            return coerce(environment(interp, frame, value.name), t)
    if isinstance(expression, CallExpression) and str(expression.called).startswith("empty"):
        return default_value(t)
    raise Unsupported(f"default argument {expression}")


def _arguments(
    interp: "Interpreter", function: Function, entry: VyperEntry, frame: Frame
) -> list[Value]:
    types = [type_of(p) for p in function.parameters]
    args = _decode(frame.message.data[4:], types[: entry.arity])
    for param, value, t in zip(function.parameters, args, types, strict=False):
        validate_argument(value, t)
        _check_declared_bound(param, value)
    defaults = function._default_args_as_expressions
    missing = len(function.parameters) - entry.arity
    for expression, t in zip(
        defaults[len(defaults) - missing :], types[entry.arity :], strict=True
    ):
        args.append(default_argument(interp, frame, expression, t))
    return args


def dispatch(interp: "Interpreter", instance: ContractInstance, message: Message) -> bytes:
    entry = interp.vyper_entry_points(instance.contract).get(message.data[:4])
    if len(message.data) < 4 or entry is None:
        return fallback(interp, instance, message)
    if isinstance(entry.target, StateVariable):
        if message.value:
            raise Revert(b"", "getter received value")
        return getter(interp, instance, entry, message)
    function = entry.target
    if message.value and not function.payable:
        raise Revert(b"", "non-payable function received value")
    args = _arguments(interp, function, entry, Frame(function, instance, message))
    return _encoded_results(interp, instance, function, args, message)


def _encoded_results(
    interp: "Interpreter",
    instance: ContractInstance,
    function: Function,
    args: list[Value],
    message: Message,
) -> bytes:
    results = interp.call(function, args, instance, message)
    results = [interp.materialize(instance.storage, value) for value in results]
    return abi_encode(results, [type_of(r) for r in function.returns])


def fallback(interp: "Interpreter", instance: ContractInstance, message: Message) -> bytes:
    target = next((f for f in instance.contract.functions if f.is_fallback), None)
    if target is None:
        raise Revert(b"", "no function matches the selector")
    if message.value and not target.payable:
        raise Revert(b"", "non-payable __default__ received value")
    return _encoded_results(interp, instance, target, [], message)


def getter(
    interp: "Interpreter", instance: ContractInstance, entry: VyperEntry, message: Message
) -> bytes:
    """A public variable returns its whole value (a struct as one tuple)."""
    var = entry.target
    assert isinstance(var, StateVariable)
    if var.is_constant:
        return abi_encode([interp.constant_of(instance, message, var)], [type_of(var)])
    if var.is_immutable:
        value = instance.immutables.get(var, default_value(type_of(var)))
        return abi_encode([value], [type_of(var)])
    types = entry_types(entry)
    args = _decode(message.data[4:], types)
    _check_getter_arguments(var, args, types)
    storage = instance.storage
    ref = interp.state_ref(instance, var)
    for arg in args:
        if isinstance(unalias(ref.type), MappingType):
            ref = storage.mapping_entry(ref, arg)
        elif isinstance(arg, int) and not isinstance(arg, bool):
            ref = storage.element(ref, arg)
        else:
            raise Revert(b"", "getter index")
    return abi_encode([storage.to_memory(ref)], [ref.type])


# Reentrancy lock -----------------------------------------------------------------------------


def has_lock(function: Function) -> bool:
    return any(m.name == LOCK and m.entry_point is None for m in function.modifiers)


@contextmanager
def reentrancy_lock(world: World, address: int, function: Function) -> Generator[None]:
    if address in world.locks:
        raise Revert(b"", f"{function.canonical_name}: reentrancy lock held")
    if function.view:
        yield
        return
    world.locks.add(address)
    try:
        yield
    finally:
        world.locks.discard(address)


def callables(contract: Contract) -> list[tuple[str, list[Type], bool]]:
    """(name, calldata types, payable) of each function of the ABI."""
    result: list[tuple[str, list[Type], bool]] = []
    for entry in entry_points(contract).values():
        name = entry.target.name or ""
        payable = isinstance(entry.target, Function) and entry.target.payable
        result.append((name, entry_types(entry), payable))
    return result
