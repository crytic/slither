from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.variables import Variable
from slither.slithir.operations.operation import Operation


class OperationWithLValue[L: Variable | None](Operation):
    """
    Operation with a lvalue, of type L: each operation states what it writes (a Member always
    writes a ReferenceVariable, a call may write nothing)
    """

    # _lvalue is a slot of Operation (see there)
    __slots__ = ()

    _lvalue: L

    @property
    def lvalue(self) -> L:
        return self._lvalue

    @lvalue.setter
    def lvalue(self, lvalue: L) -> None:
        self._lvalue = lvalue

    @property
    def used(self) -> list[SourceMapping | None]:
        return [*self.read, self.lvalue]
