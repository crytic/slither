import logging
from enum import Enum

from slither.core.declarations import Function
from slither.core.solidity_types import ElementaryType, Type
from slither.core.variables.variable import Variable
from slither.slithir.exceptions import SlithIRError
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.operations.operation import Operation
from slither.slithir.utils.utils import is_valid_lvalue, is_valid_rvalue, LVALUE, RVALUE
from slither.slithir.variables import ReferenceVariable, TemporaryVariable
from slither.slithir.variables.constant import Constant

logger = logging.getLogger("BinaryOperationIR")


class BinaryType(Enum):
    POWER = "**"
    MULTIPLICATION = "*"
    DIVISION = "/"
    MODULO = "%"
    ADDITION = "+"
    SUBTRACTION = "-"
    LEFT_SHIFT = "<<"
    RIGHT_SHIFT = ">>"
    AND = "&"
    CARET = "^"
    OR = "|"
    LESS = "<"
    GREATER = ">"
    LESS_EQUAL = "<="
    GREATER_EQUAL = ">="
    EQUAL = "=="
    NOT_EQUAL = "!="
    ANDAND = "&&"
    OROR = "||"

    @staticmethod
    def return_bool(operation_type: "BinaryType") -> bool:
        return operation_type in [
            BinaryType.OROR,
            BinaryType.ANDAND,
            BinaryType.LESS,
            BinaryType.GREATER,
            BinaryType.LESS_EQUAL,
            BinaryType.GREATER_EQUAL,
            BinaryType.EQUAL,
            BinaryType.NOT_EQUAL,
        ]

    @staticmethod
    def keeps_left_type(operation_type: "BinaryType") -> bool:
        """Shifts and exponentiation have the type of their left operand, whatever the right one"""
        return operation_type in (BinaryType.POWER, BinaryType.LEFT_SHIFT, BinaryType.RIGHT_SHIFT)

    @staticmethod
    def get_type(operation_type: str) -> "BinaryType":
        try:
            return BinaryType(operation_type)
        except ValueError as error:
            raise SlithIRError(f"get_type: Unknown operation type {operation_type}") from error

    def can_be_checked_for_overflow(self) -> bool:
        return self in [
            BinaryType.POWER,
            BinaryType.MULTIPLICATION,
            BinaryType.ADDITION,
            BinaryType.SUBTRACTION,
            BinaryType.DIVISION,
        ]


def binary_type_operand(
    left: RVALUE | Function, right: RVALUE | Function, operation_type: BinaryType
) -> RVALUE:
    """The operand whose type is the type of an arithmetic or bitwise operation.

    A literal operand is converted to the type of the other operand, so `-5 * x` with `x` an
    int16 is an int16. Shifts and exponentiation keep the type of their left operand.
    """
    keeps_left_type = BinaryType.keeps_left_type(operation_type)
    operand = left
    if isinstance(left, Constant) and not isinstance(right, Constant) and not keeps_left_type:
        if right.type is not None:
            operand = right
    if isinstance(operand, Function):
        raise SlithIRError(f"The function {operand} is an operand of {operation_type.value}")
    return operand


class Binary(OperationWithLValue[Variable]):
    __slots__ = ("_type", "_variables", "assignment_operator", "common_type")

    def __init__(
        self,
        result: Variable,
        left_variable: RVALUE | Function,
        right_variable: RVALUE | Function,
        operation_type: BinaryType,
    ) -> None:
        assert is_valid_rvalue(left_variable) or isinstance(left_variable, Function)
        assert is_valid_rvalue(right_variable) or isinstance(right_variable, Function)
        assert is_valid_lvalue(result)
        assert isinstance(operation_type, BinaryType)
        super().__init__()
        self._variables: list[RVALUE | Function] = [left_variable, right_variable]
        self._type = operation_type
        self._lvalue = result
        # The type solc converts both operands to (BinaryOperation.common_type), if it said
        self.common_type: Type | None = None
        # The compound assignment the operation implements (`+=` for `a += b`), if any
        self.assignment_operator: str | None = None
        # A declared variable keeps its declared type, as in `s &= x` with s an int32
        if result.type is not None and not isinstance(result, TemporaryVariable):
            return
        if BinaryType.return_bool(operation_type):
            result.set_type(ElementaryType("bool"))
        else:
            result.set_type(binary_type_operand(left_variable, right_variable, operation_type).type)

    def inherit_source(self, other: Operation) -> None:
        super().inherit_source(other)
        if isinstance(other, Binary):
            self.common_type = other.common_type
            self.assignment_operator = other.assignment_operator

    @property
    def read(self) -> list[RVALUE | LVALUE | Function]:
        return [self.variable_left, self.variable_right]

    @property
    def get_variable(self) -> list[RVALUE | Function]:
        return self._variables

    @property
    def variable_left(self) -> RVALUE | Function:
        return self._variables[0]

    @property
    def variable_right(self) -> RVALUE | Function:
        return self._variables[1]

    @property
    def type(self) -> BinaryType:
        return self._type

    @property
    def type_str(self) -> str:
        if self.node.scope.is_checked and self._type.can_be_checked_for_overflow():
            return "(c)" + str(self._type.value)
        return str(self._type.value)

    def __str__(self) -> str:
        lvalue = self.lvalue
        if isinstance(lvalue, ReferenceVariable):
            points = lvalue.points_to
            while isinstance(points, ReferenceVariable):
                points = points.points_to
            return f"{lvalue!s}(-> {points}) = {self.variable_left} {self.type_str} {self.variable_right}"

        return f"{lvalue!s}({lvalue.type}) = {self.variable_left} {self.type_str} {self.variable_right}"
