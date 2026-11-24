"""
Minimal SlithIR evaluator for the Vyper differential tests.

TEST-ONLY STAND-IN: this is not the SlithIR interpreter. It evaluates the non-SSA IR of the
subset of operations the differential corpus uses (no external calls, no events), with
Vyper's semantics: every integer operation is checked, ``convert`` reverts instead of
truncating, indexing past the length of an array reverts, a ``DynArray`` cannot grow past its
bound, and division truncates toward zero. Replace it with the SlithIR interpreter once it
lands.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations.contract import Contract
from slither.core.declarations.enum import Enum
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import (
    SolidityVariable,
    SolidityVariableComposed,
)
from slither.core.declarations.structure import Structure
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.elementary_type import ElementaryType, MaxValues, MinValues
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    Condition,
    Delete,
    EventCall,
    Index,
    InitArray,
    InternalCall,
    Length,
    Member,
    NewStructure,
    Operation,
    Return,
    SolidityCall,
    TypeConversion,
    Unary,
    UnaryType,
    Unpack,
)
from slither.slithir.variables import Constant, ReferenceVariable


class Revert(Exception):
    """The evaluated code reverted."""


class Unsupported(Exception):
    """The code uses an operation the evaluator does not model."""


@dataclass
class Location:
    """Where a reference variable points: an element of a container."""

    container: Any
    key: Any

    def get(self) -> Any:
        return self.container[self.key]

    def set(self, value: Any) -> None:
        self.container[self.key] = value


@dataclass
class LengthLocation:
    """The length of an array, which push and pop write to."""

    array: list[Any]
    element_type: Type
    max_length: int | None

    def get(self) -> int:
        return len(self.array)

    def set(self, value: int) -> None:
        if self.max_length is not None and value > self.max_length:
            raise Revert("DynArray bound exceeded")
        while len(self.array) < value:
            self.array.append(default_value(self.element_type))
        del self.array[value:]


def default_value(t: Type | None) -> Any:  # noqa: PLR0911
    if isinstance(t, ElementaryType):
        if t.name == "bool":
            return False
        if t.name in ("bytes", "string"):
            return b"" if t.name == "bytes" else ""
        return 0
    if isinstance(t, MappingType):
        return {}
    if isinstance(t, ArrayType):
        if t.is_dynamic or t.length_value is None:
            return []
        return [default_value(t.type) for _ in range(int(str(t.length_value)))]
    if isinstance(t, UserDefinedType) and isinstance(t.type, Structure):
        return {e.name: default_value(e.type) for e in t.type.elems_ordered}
    return 0


def _bounds(t: Type | None) -> tuple[int, int] | None:
    if isinstance(t, ElementaryType) and t.name.startswith(("int", "uint")):
        return MinValues[t.name], MaxValues[t.name]
    if isinstance(t, ElementaryType) and t.name == "address":
        return 0, 2**160 - 1
    return None


def checked(value: int, t: Type | None) -> int:
    bounds = _bounds(t)
    if bounds is not None and not bounds[0] <= value <= bounds[1]:
        raise Revert(f"{value} out of range for {t}")
    return value


def wrapped(value: int, t: Type | None) -> int:
    bounds = _bounds(t)
    if bounds is None:
        return value
    low, high = bounds
    span = high - low + 1
    return (value - low) % span + low


def _truncating_division(a: int, b: int) -> int:
    if b == 0:
        raise Revert("division by zero")
    quotient = abs(a) // abs(b)
    return quotient if (a >= 0) == (b >= 0) else -quotient


def _modulo(a: int, b: int) -> int:
    if b == 0:
        raise Revert("modulo by zero")
    return a - b * _truncating_division(a, b)


_COMPARISONS: dict[BinaryType, Callable[[Any, Any], bool]] = {
    BinaryType.LESS: lambda a, b: a < b,
    BinaryType.GREATER: lambda a, b: a > b,
    BinaryType.LESS_EQUAL: lambda a, b: a <= b,
    BinaryType.GREATER_EQUAL: lambda a, b: a >= b,
    BinaryType.EQUAL: lambda a, b: a == b,
    BinaryType.NOT_EQUAL: lambda a, b: a != b,
    BinaryType.ANDAND: lambda a, b: bool(a and b),
    BinaryType.OROR: lambda a, b: bool(a or b),
}

_ARITHMETIC: dict[BinaryType, Callable[[int, int], int]] = {
    BinaryType.ADDITION: lambda a, b: a + b,
    BinaryType.SUBTRACTION: lambda a, b: a - b,
    BinaryType.MULTIPLICATION: lambda a, b: a * b,
    BinaryType.DIVISION: _truncating_division,
    BinaryType.MODULO: _modulo,
    BinaryType.POWER: lambda a, b: a**b,
    BinaryType.AND: lambda a, b: a & b,
    BinaryType.OR: lambda a, b: a | b,
    BinaryType.CARET: lambda a, b: a ^ b,
}


def _isqrt(x: int) -> int:
    import math

    return math.isqrt(x)


_UNSAFE: dict[str, Callable[[int, int], int]] = {
    "unsafe_add()": lambda a, b: a + b,
    "unsafe_sub()": lambda a, b: a - b,
    "unsafe_mul()": lambda a, b: a * b,
    "unsafe_div()": lambda a, b: 0 if b == 0 else _truncating_division(a, b),
}


@dataclass
class Environment:
    sender: int
    self_address: int


class Frame:
    def __init__(self) -> None:
        self.values: dict[Variable, Any] = {}
        self.condition = False


class Evaluator:
    """Evaluates the functions of a contract over a shared storage."""

    def __init__(self, contract: Contract, environment: Environment) -> None:
        self.contract = contract
        self.environment = environment
        self.storage: dict[StateVariable, Any] = {
            v: default_value(v.type) for v in contract.state_variables
        }
        for function in contract.functions:
            if function.name == "slitherConstructorConstantVariables":
                self.call(function, [])

    # region Values

    def _read(self, variable: Any, frame: Frame) -> Any:  # noqa: PLR0911
        if isinstance(variable, Constant):
            return self._constant(variable)
        if isinstance(variable, StateVariable):
            return self.storage[variable]
        if isinstance(variable, ReferenceVariable):
            location = frame.values[variable]
            return location.get()
        if isinstance(variable, SolidityVariableComposed):
            return self._environment_variable(variable.name)
        if isinstance(variable, SolidityVariable) and variable.name == "self":
            return self.environment.self_address
        if isinstance(variable, list):
            return [self._read(v, frame) for v in variable]
        if variable in frame.values:
            return frame.values[variable]
        if isinstance(variable, Variable):
            return default_value(variable.type)
        raise Unsupported(f"Cannot read {variable!r}")

    def _constant(self, constant: Constant) -> Any:
        value = constant.value
        if isinstance(value, str) and constant.type == ElementaryType("bytes"):
            return bytes.fromhex(value.removeprefix("0x"))
        if (
            isinstance(value, str)
            and constant.type is not None
            and str(constant.type).startswith("bytes")
        ):
            return int(value, 16)
        return value

    def _environment_variable(self, name: str) -> Any:
        if name == "msg.sender":
            return self.environment.sender
        if name == "msg.value":
            return 0
        raise Unsupported(f"Environment variable {name}")

    def _write(self, variable: Any, value: Any, frame: Frame) -> None:
        if isinstance(variable, ReferenceVariable) and variable in frame.values:
            frame.values[variable].set(value)
        elif isinstance(variable, StateVariable):
            self.storage[variable] = value
        else:
            frame.values[variable] = value

    def _container(self, variable: Any, frame: Frame) -> Any:
        """The container itself (not a copy) that variable designates."""
        if isinstance(variable, StateVariable):
            return self.storage[variable]
        if isinstance(variable, ReferenceVariable):
            return frame.values[variable].get()
        if variable not in frame.values:
            frame.values[variable] = default_value(variable.type)
        return frame.values[variable]

    # endregion
    # region Calls

    def call(self, function: Function, arguments: list[Any]) -> list[Any]:
        frame = Frame()
        for parameter, argument in zip(function.parameters, arguments, strict=True):
            frame.values[parameter] = copy.deepcopy(argument)
        node = function.entry_point
        steps = 0
        while node is not None:
            steps += 1
            if steps > 100_000:
                raise Unsupported("Too many steps")
            returned = self._run_node(node, frame)
            if returned is not None:
                return returned
            node = self._next(node, frame)
        return []

    def _next(self, node: Node, frame: Frame) -> Node | None:
        if node.type in (NodeType.IF, NodeType.IFLOOP):
            return node.son_true if frame.condition else node.son_false
        return node.sons[0] if node.sons else None

    def _run_node(self, node: Node, frame: Frame) -> list[Any] | None:
        for ir in node.irs:
            if isinstance(ir, Return):
                return [copy.deepcopy(self._read(v, frame)) for v in ir.values]
            self._execute(ir, frame)
        if node.type == NodeType.RETURN:
            return []
        return None

    # endregion
    # region Operations

    def _execute(self, ir: Operation, frame: Frame) -> None:  # noqa: PLR0912
        if isinstance(ir, Assignment):
            self._write(ir.lvalue, copy.deepcopy(self._read(ir.rvalue, frame)), frame)
        elif isinstance(ir, Binary):
            self._binary(ir, frame)
        elif isinstance(ir, Unary):
            self._unary(ir, frame)
        elif isinstance(ir, Condition):
            frame.condition = bool(self._read(ir.value, frame))
        elif isinstance(ir, TypeConversion):
            value = self._read(ir.variable, frame)
            self._write(ir.lvalue, self._convert(value, ir.variable.type, ir.type), frame)
        elif isinstance(ir, (Index, Member, Length)):
            self._reference(ir, frame)
        elif isinstance(ir, InitArray):
            self._write(ir.lvalue, self._read(ir.init_values, frame), frame)
        elif isinstance(ir, Unpack):
            self._write(ir.lvalue, copy.deepcopy(frame.values[ir.tuple][ir.index]), frame)
        elif isinstance(ir, NewStructure):
            fields = [e.name for e in ir.structure.elems_ordered]
            values = [copy.deepcopy(self._read(a, frame)) for a in ir.arguments]
            self._write(ir.lvalue, dict(zip(fields, values, strict=True)), frame)
        elif isinstance(ir, Delete):
            self._write(ir.lvalue, default_value(ir.lvalue.type), frame)
        elif isinstance(ir, InternalCall):
            self._internal_call(ir, frame)
        elif isinstance(ir, SolidityCall):
            self._solidity_call(ir, frame)
        elif not isinstance(ir, EventCall):
            raise Unsupported(f"Operation {type(ir).__name__}: {ir}")

    def _binary(self, ir: Binary, frame: Frame) -> None:
        left = self._read(ir.variable_left, frame)
        right = self._read(ir.variable_right, frame)
        if ir.type in _COMPARISONS:
            self._write(ir.lvalue, _COMPARISONS[ir.type](left, right), frame)
            return
        result_type = ir.lvalue.type
        if ir.type == BinaryType.LEFT_SHIFT:
            self._write(ir.lvalue, wrapped(left << right, result_type), frame)
            return
        if ir.type == BinaryType.RIGHT_SHIFT:
            self._write(ir.lvalue, left >> right, frame)
            return
        if ir.type not in _ARITHMETIC:
            raise Unsupported(f"Binary {ir.type}")
        self._write(ir.lvalue, checked(_ARITHMETIC[ir.type](left, right), result_type), frame)

    def _unary(self, ir: Unary, frame: Frame) -> None:
        value = self._read(ir.rvalue, frame)
        if ir.type == UnaryType.BANG:
            self._write(ir.lvalue, not value, frame)
            return
        bounds = _bounds(ir.lvalue.type)
        if bounds is not None and bounds[0] == 0:
            self._write(ir.lvalue, bounds[1] ^ value, frame)
        else:
            self._write(ir.lvalue, ~value, frame)

    def _convert(self, value: Any, source: Any, target: Type) -> Any:
        if isinstance(target, UserDefinedType) and isinstance(target.type, (Enum, Contract)):
            return value
        if not isinstance(target, ElementaryType):
            raise Unsupported(f"Conversion to {target}")
        if isinstance(value, bool):
            value = int(value)
        if target.name == "bool":
            return value != 0
        if _bounds(target) is not None and isinstance(value, int):
            # Vyper's convert reverts on values that do not fit
            return checked(value, target)
        raise Unsupported(f"Conversion of {source} to {target}")

    def _reference(self, ir: Index | Member | Length, frame: Frame) -> None:
        if isinstance(ir, Length):
            array = self._container(ir.value, frame)
            value_type = ir.value.type
            element_type = value_type.type if isinstance(value_type, ArrayType) else None
            if element_type is None:
                raise Unsupported(f"Length of {value_type}")
            bound = value_type.max_length if isinstance(value_type, BoundedArrayType) else None
            frame.values[ir.lvalue] = LengthLocation(array, element_type, bound)
            return
        container = self._container(ir.variable_left, frame)
        if isinstance(ir, Member):
            frame.values[ir.lvalue] = Location(container, str(ir.variable_right))
            return
        key = self._read(ir.variable_right, frame)
        left_type = ir.variable_left.type
        if isinstance(left_type, MappingType):
            if key not in container:
                container[key] = default_value(left_type.type_to)
        elif not 0 <= key < len(container):
            raise Revert("index out of bounds")
        frame.values[ir.lvalue] = Location(container, key)

    def _internal_call(self, ir: InternalCall, frame: Frame) -> None:
        function = ir.function
        if not isinstance(function, Function):
            raise Unsupported(f"Internal call to {function}")
        arguments = [self._read(a, frame) for a in ir.arguments]
        returned = self.call(function, arguments)
        if ir.lvalue is not None:
            self._write(ir.lvalue, returned if len(returned) > 1 else returned[0], frame)

    def _solidity_call(self, ir: SolidityCall, frame: Frame) -> None:  # noqa: PLR0912
        name = ir.function.name
        arguments = [self._read(a, frame) for a in ir.arguments]
        result_type = ir.lvalue.type if ir.lvalue is not None else None
        result: Any = None
        if name in ("require(bool)", "require(bool,string)", "assert(bool)"):
            if not arguments[0]:
                raise Revert(name)
        elif name in ("revert()", "revert(string)", "raw_revert(bytes)"):
            raise Revert(name)
        elif name in _UNSAFE:
            result = wrapped(_UNSAFE[name](arguments[0], arguments[1]), result_type)
        elif name == "min()":
            result = min(arguments)
        elif name == "max()":
            result = max(arguments)
        elif name == "pow_mod256()":
            result = pow(arguments[0], arguments[1], 2**256)
        elif name == "isqrt()":
            result = _isqrt(arguments[0])
        elif name == "addmod(uint256,uint256,uint256)":
            result = (arguments[0] + arguments[1]) % _nonzero(arguments[2])
        elif name == "mulmod(uint256,uint256,uint256)":
            result = (arguments[0] * arguments[1]) % _nonzero(arguments[2])
        elif name == "empty()":
            result = default_value(result_type if isinstance(result_type, Type) else None)
        elif name == "vyper.contains()":
            result = arguments[1] in arguments[0]
        else:
            raise Unsupported(f"Builtin {name}")
        if ir.lvalue is not None:
            self._write(ir.lvalue, result, frame)

    # endregion


def _nonzero(value: int) -> int:
    if value == 0:
        raise Revert("modulo by zero")
    return value


__all__ = ["Environment", "Evaluator", "Revert", "Unsupported"]
