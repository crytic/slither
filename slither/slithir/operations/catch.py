from slither.core.cfg.try_catch import TryCatchClauseKind
from slither.core.variables.local_variable import LocalVariable
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.variables.local_variable import LocalIRVariable


class Catch(OperationWithLValue[LocalVariable | None]):
    """
    Entry of a catch clause: the try call reverted and the revert data matched the clause.
    lvalue receives the decoded revert data when the clause names a parameter:
    - Error: the reason string of Error(string)
    - Panic: the code of Panic(uint256)
    - any: the raw revert data (bytes), or nothing for `catch { }`
    """

    __slots__ = ("_kind",)

    def __init__(
        self, lvalue: LocalVariable | LocalIRVariable | None, kind: TryCatchClauseKind
    ) -> None:
        super().__init__()
        assert kind is not TryCatchClauseKind.SUCCESS
        self._lvalue = lvalue
        self._kind = kind

    @property
    def kind(self) -> TryCatchClauseKind:
        return self._kind

    @property
    def read(self) -> list[LocalVariable]:
        return []

    def __str__(self) -> str:
        if self.lvalue is None:
            return f"CATCH {self.kind}"
        return f"{self.lvalue}({self.lvalue.type}) = CATCH {self.kind}"
