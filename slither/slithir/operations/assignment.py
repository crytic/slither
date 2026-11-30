import logging

from slither.core.declarations.function import Function
from slither.core.solidity_types import Type
from slither.core.variables import Variable
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.utils.utils import is_valid_lvalue, is_valid_rvalue, RVALUE, LVALUE
from slither.slithir.variables import TupleVariable, ReferenceVariable

logger = logging.getLogger("AssignmentOperationIR")


class Assignment(OperationWithLValue):
    __slots__ = ("_rvalue", "_variable_return_type")

    def __init__(
        self,
        left_variable: LVALUE,
        right_variable: RVALUE | Function | TupleVariable,
        # str: the typeString from the solc/yul AST parsers
        variable_return_type: Type | list[Type] | Function | str | None,
    ) -> None:
        assert is_valid_lvalue(left_variable)
        assert is_valid_rvalue(right_variable) or isinstance(
            right_variable, (Function, TupleVariable)
        )
        super().__init__()
        self._lvalue = left_variable
        self._rvalue: RVALUE | Function | TupleVariable = right_variable
        self._variable_return_type = variable_return_type

    @property
    def variables(self) -> list[Variable | RVALUE | Function | TupleVariable | None]:
        # Derived from the fields: the SSA conversion replaces the lvalue after construction
        return [self._lvalue, self._rvalue]

    @property
    def read(self) -> list[RVALUE | Function | TupleVariable]:
        return [self.rvalue]

    @property
    def variable_return_type(self) -> Type | list[Type] | Function | str | None:
        return self._variable_return_type

    @property
    def rvalue(self) -> RVALUE | Function | TupleVariable:
        return self._rvalue

    def __str__(self) -> str:
        lvalue = self.lvalue

        # When rvalues are functions, we want to properly display their return type
        # Fix: https://github.com/crytic/slither/issues/2266
        if isinstance(self.rvalue.type, list):
            rvalue_type = ",".join(f"{rvalue_type}" for rvalue_type in self.rvalue.type)
        else:
            rvalue_type = f"{self.rvalue.type}"

        assert lvalue
        if lvalue and isinstance(lvalue, ReferenceVariable):
            points = lvalue.points_to
            while isinstance(points, ReferenceVariable):
                points = points.points_to
            return f"{lvalue}({lvalue.type}) (->{points}) := {self.rvalue}({rvalue_type})"

        return f"{lvalue}({lvalue.type}) := {self.rvalue}({rvalue_type})"
