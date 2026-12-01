from slither.core.source_mapping.source_mapping import SourceMapping
from slither.slithir.operations.operation import Operation


class Placeholder(Operation):
    """SSA only: the `_` of a modifier, where the body of the modified function runs.

    Its STATE results (Operation.ssa_results) are the state variables the body may change.
    """

    __slots__ = ()

    @property
    def read(self) -> list[SourceMapping]:
        return []

    def __str__(self) -> str:
        return "PLACEHOLDER"
