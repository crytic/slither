"""
Description of the clauses of a try/catch statement.

The TRY node holds the external call (or contract creation). Its sons are the clause
nodes: one CATCH_NORMAL node (the success clause, reached when the call returns) and one
CATCH_ERROR node per catch clause (reached when the call reverts). Each clause node carries
a TryCatchClause describing which outcome of the call it handles and which variables the
clause defines on entry. All the clauses flow into one ENDTRY node.
"""

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from slither.core.variables.local_variable import LocalVariable


class TryCatchClauseKind(Enum):
    # try ... returns (...) { } : the call succeeded and its return data was decoded
    SUCCESS = "success"
    # catch Error(string memory reason) { } : revert with an Error(string) payload
    ERROR = "Error"
    # catch Panic(uint code) { } : revert with a Panic(uint256) payload
    PANIC = "Panic"
    # catch (bytes memory data) { } or catch { } : any revert not caught by a clause above
    ANY = "any"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class TryCatchClause:
    """
    kind: which outcome of the try call the clause handles
    parameters: the variables defined when entering the clause, by position.
        For SUCCESS, one entry per value in returns(...); otherwise at most one entry
        (the revert reason, the panic code or the raw revert data).
        An entry is None when the parameter is unnamed.
    """

    kind: TryCatchClauseKind
    parameters: tuple["LocalVariable | None", ...] = ()

    @property
    def is_exceptional(self) -> bool:
        return self.kind is not TryCatchClauseKind.SUCCESS
