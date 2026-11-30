"""
Make the implicit conversions of Solidity explicit in SlithIR.

Solidity converts a value to another type without a cast when it is assigned, passed as an
argument, returned, used as a mapping key or array index, or combined with a value of another
type in a binary operation. Each such conversion becomes a TypeConversion operation, so every
operation reads values of the type it expects. A literal is typed with its target type instead.

Only the conversions Solidity allows implicitly are added: an integer or fixed-size bytes type
to a wider one of the same kind, a contract to one of its bases, and a literal to the type it
is used as. The common type of a binary operation is the one solc reports when it is elementary.
"""

from typing import TYPE_CHECKING, TypeVar

from slither.core.cfg.scope import Scope
from slither.core.declarations import Contract, Function
from slither.core.expressions.binary_operation import BinaryOperation
from slither.core.solidity_types import ArrayType, ElementaryType, MappingType, UserDefinedType
from slither.core.solidity_types.elementary_type import Int, MaxValues, MinValues, Uint
from slither.core.solidity_types.type import Type
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    HighLevelCall,
    Index,
    InternalCall,
    NewContract,
    NewStructure,
    Operation,
    Return,
    TypeConversion,
)
from slither.slithir.utils.utils import LVALUE, RVALUE
from slither.slithir.variables import Constant, ReferenceVariable, TemporaryVariable, TupleVariable
from slither.slithir.variables.constant import fixed_bytes_size

if TYPE_CHECKING:
    from slither.core.cfg.node import Node

_V = TypeVar("_V")
_INTEGERS = (Uint, Int)
_INTEGER_NAMES = Int + Uint


def _is_fixed_bytes(elementary_type: ElementaryType) -> bool:
    return fixed_bytes_size(elementary_type) is not None


def _is_widening(source: ElementaryType, target: ElementaryType) -> bool:
    """uintN to uintM, intN to intM and bytesN to bytesM with N < M"""
    for family in _INTEGERS:
        if source.name in family and target.name in family:
            return (source.size or 0) < (target.size or 0)
    if _is_fixed_bytes(source) and _is_fixed_bytes(target):
        return (source.size or 0) < (target.size or 0)
    return False


def _same_kind(source: Type, target: Type) -> bool:
    """Both integers, or both fixed-size bytes"""
    if not isinstance(source, ElementaryType) or not isinstance(target, ElementaryType):
        return False
    if source.name in _INTEGER_NAMES and target.name in _INTEGER_NAMES:
        return True
    return _is_fixed_bytes(source) and _is_fixed_bytes(target)


def is_implicitly_convertible(source: Type, target: Type) -> bool:
    """Return true if Solidity converts a non-literal value of type source to target implicitly"""
    if isinstance(source, ElementaryType) and isinstance(target, ElementaryType):
        return _is_widening(source, target)
    if isinstance(source, UserDefinedType) and isinstance(target, UserDefinedType):
        derived, base = source.type, target.type
        return (
            isinstance(derived, Contract)
            and isinstance(base, Contract)
            and (base in derived.inheritance)
        )
    return False


def _typed_integer_literal(constant: Constant, target: ElementaryType) -> Constant | None:
    value = constant.value
    # Integer types always have a maximum (only bytes types may not)
    max_value = MaxValues[target.name]
    if (
        not isinstance(value, int)
        or max_value is None
        or not MinValues[target.name] <= value <= max_value
    ):
        return None
    if constant.subdenomination is not None:
        return Constant(constant.original_value, target, constant.subdenomination)
    # The original value can be a folded expression (1 + 2): keep it as the source text
    return Constant(str(value), target, original_value=constant.original_value)


def _typed_string_literal(constant: Constant, target: ElementaryType) -> Constant | None:
    value = constant.value
    assert isinstance(value, str)
    size = fixed_bytes_size(target)
    if size is None:
        return Constant(value, target, original_value=constant.original_value)
    # A bytesN constant is stored in hex (a string of digits would be read as a number), and a
    # string literal is left-aligned in its bytesN
    data = constant.bytes_value()
    if data is None:
        data = value.encode("utf-8")
    if len(data) > size:
        return None
    hex_value = "0x" + data.ljust(size, b"\0").hex()
    return Constant(hex_value, target, original_value=constant.original_value)


def _typed_literal(constant: Constant, target: Type) -> Constant | None:
    """The literal typed as target, or None if the literal cannot take that type"""
    source = constant.type
    if not isinstance(source, ElementaryType) or not isinstance(target, ElementaryType):
        return None
    if source == target:
        return None
    if source.name in _INTEGER_NAMES and target.name in _INTEGER_NAMES:
        return _typed_integer_literal(constant, target)
    if source.name == "string" and (target.name == "bytes" or _is_fixed_bytes(target)):
        return _typed_string_literal(constant, target)
    return None


class _Converter:
    """Build the conversions of the operands of the operations of one node"""

    def __init__(self, node: "Node") -> None:
        self._node = node
        self.conversions: list[Operation] = []

    def convert(
        self, value: _V, target: object, trusted: bool = False
    ) -> _V | TemporaryVariable | Constant:
        """
        Return the value converted to target, adding the TypeConversion if needed.
        trusted: solc checked that the value converts to target, so a difference between two
        integer (or two fixed bytes) types is a conversion, even if the IR typed the value
        wider than solc did (literal arithmetic such as 1 + 2 is typed uint256)
        """
        # Only elementary and contract types convert implicitly
        if not isinstance(target, (ElementaryType, UserDefinedType)) or not isinstance(
            value, Variable
        ):
            return value
        if isinstance(value, Constant):
            return _typed_literal(value, target) or value
        source = value.type
        if not isinstance(source, Type) or source == target:
            return value
        if not is_implicitly_convertible(source, target) and not (
            trusted and _same_kind(source, target)
        ):
            return value
        result = TemporaryVariable(self._node)
        result.set_type(target)
        conversion = TypeConversion(result, value, target)
        conversion.set_node(self._node)
        self.conversions.append(conversion)
        return result


def _common_type(ir: Binary) -> tuple[Type | None, bool]:
    """The type both operands of ir are converted to, and whether solc reported it"""
    expression = ir.expression
    if isinstance(expression, BinaryOperation) and expression.common_type is not None:
        return expression.common_type, True
    left, right = ir.variable_left, ir.variable_right
    left_type = left.type if isinstance(left, Variable) else None
    right_type = right.type if isinstance(right, Variable) else None
    if not isinstance(left_type, Type) or not isinstance(right_type, Type):
        return None, False
    if isinstance(left, Constant) != isinstance(right, Constant):
        return (right_type if isinstance(left, Constant) else left_type), False
    if is_implicitly_convertible(left_type, right_type):
        return right_type, False
    if is_implicitly_convertible(right_type, left_type):
        return left_type, False
    return None, False


def _convert_binary(ir: Binary, converter: _Converter) -> Operation:
    # The right operand of a shift or an exponentiation keeps its own type
    lvalue = ir.lvalue
    if lvalue is None:
        return ir
    if BinaryType.keeps_left_type(ir.type):
        # The left operand may have been retyped since ir was built, as in `(-2 % x32) ** 1`
        left = ir.variable_left
        if isinstance(lvalue, TemporaryVariable) and isinstance(left, Variable):
            if not isinstance(left, Constant) and isinstance(left.type, Type):
                lvalue.set_type(left.type)
        return ir
    target, trusted = _common_type(ir)
    if target is None:
        return ir
    left = converter.convert(ir.variable_left, target, trusted)
    right = converter.convert(ir.variable_right, target, trusted)
    if not BinaryType.return_bool(ir.type) and isinstance(lvalue, TemporaryVariable):
        lvalue.set_type(target)
    if left is ir.variable_left and right is ir.variable_right:
        return ir
    return Binary(lvalue, left, right, ir.type)


def _index_type(container: object) -> Type | None:
    if isinstance(container, MappingType):
        return container.type_from
    if isinstance(container, ArrayType):
        return ElementaryType("uint256")
    if isinstance(container, ElementaryType) and (
        container.name == "bytes" or _is_fixed_bytes(container)
    ):
        return ElementaryType("uint256")
    return None


def _convert_index(ir: Index, converter: _Converter) -> Operation:
    lvalue, container = ir.lvalue, ir.variable_left
    if not isinstance(lvalue, ReferenceVariable) or not isinstance(container, Variable):
        return ir
    right = converter.convert(ir.variable_right, _index_type(container.type), trusted=True)
    if right is ir.variable_right:
        return ir
    return Index(lvalue, container, right)


def _parameter_types(ir: Operation) -> list[object] | None:
    function: Function | None = None
    if isinstance(ir, InternalCall) and isinstance(ir.function, Function):
        function = ir.function
    elif isinstance(ir, HighLevelCall) and ir.called_function is not None:
        function = ir.called_function
    elif isinstance(ir, NewContract):
        function = ir.contract_created.constructor
    elif isinstance(ir, NewStructure):
        return [element.type for element in ir.structure.elems_ordered]
    if function is None:
        return None
    return [parameter.type for parameter in function.parameters]


def _convert_arguments(
    ir: InternalCall | HighLevelCall | NewContract | NewStructure, converter: _Converter
) -> None:
    types = _parameter_types(ir)
    if types is None or len(types) != len(ir.arguments):
        return
    ir.arguments = [
        converter.convert(arg, t, trusted=True) for arg, t in zip(ir.arguments, types, strict=True)
    ]


def _convert_return(ir: Return, converter: _Converter, node: "Node") -> Operation:
    returns = node.function.returns
    values = [value for value in ir.values if isinstance(value, RVALUE)]
    if len(values) != len(ir.values) or len(values) != len(returns):
        return ir
    converted: list[RVALUE | TupleVariable | Function | None] = [
        converter.convert(value, var.type, trusted=True)
        for value, var in zip(values, returns, strict=True)
    ]
    if all(new is old for new, old in zip(converted, values, strict=True)):
        return ir
    return Return(converted)


def _convert_assignment(ir: Assignment, converter: _Converter) -> Operation:
    lvalue = ir.lvalue
    if not isinstance(lvalue, LVALUE):
        return ir
    # The type of a declared variable is the one solc checked the assignment against
    declared = not isinstance(lvalue, TemporaryVariable)
    rvalue = converter.convert(ir.rvalue, lvalue.type, trusted=declared)
    if rvalue is ir.rvalue:
        return ir
    return Assignment(lvalue, rvalue, ir.variable_return_type)


def _convert_operation(ir: Operation, converter: _Converter, node: "Node") -> Operation:
    """Return the operation reading the converted operands (ir itself if nothing changed)"""
    if isinstance(ir, Assignment):
        return _convert_assignment(ir, converter)
    if isinstance(ir, Binary):
        return _convert_binary(ir, converter)
    if isinstance(ir, Index):
        return _convert_index(ir, converter)
    if isinstance(ir, Return):
        return _convert_return(ir, converter, node)
    if isinstance(ir, (InternalCall, HighLevelCall, NewContract, NewStructure)):
        _convert_arguments(ir, converter)
    return ir


def insert_implicit_conversions(irs: list[Operation], node: "Node") -> list[Operation]:
    """Return irs with a TypeConversion before each operation that converts a value implicitly"""
    # Yul has no implicit conversions: every value is a 256-bit word
    if isinstance(node.scope, Scope) and node.scope.is_yul:
        return irs
    result: list[Operation] = []
    for ir in irs:
        converter = _Converter(node)
        new_ir = _convert_operation(ir, converter, node)
        expression = ir.expression
        if new_ir is not ir:
            new_ir.set_node(ir.node)
            if expression is not None:
                new_ir.set_expression(expression)
        for conversion in converter.conversions:
            if expression is not None:
                conversion.set_expression(expression)
        result += converter.conversions
        result.append(new_ir)
    return result


def value_before_widening(value: object, node: "Node") -> object:
    """
    Return the value a widening conversion of node converted to `value`, following chains of
    conversions (uint8 -> uint16 -> uint256), or value itself.
    Useful to reason on the range of an operand rather than on the type it was widened to.
    """
    conversions = {ir.lvalue: ir for ir in node.irs if isinstance(ir, TypeConversion) and ir.lvalue}
    while isinstance(value, TemporaryVariable) and value in conversions:
        conversion = conversions[value]
        source = conversion.variable
        source_type = source.type if isinstance(source, Variable) else None
        if not isinstance(source_type, Type) or not is_implicitly_convertible(
            source_type, conversion.type
        ):
            break
        value = source
    return value
