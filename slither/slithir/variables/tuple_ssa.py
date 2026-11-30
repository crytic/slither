"""
This class is used for the SSA version of slithIR
It is similar to the non-SSA version of slithIR
as the TupleVariable are in SSA form in both version
"""

from slither.slithir.variables.tuple import TupleVariable


class TupleVariableSSA(TupleVariable):
    __slots__ = ("_non_ssa_version",)

    def __init__(self, t: TupleVariable) -> None:
        super().__init__(t.node, t.index)

        self._non_ssa_version = t

    @property
    def non_ssa_version(self) -> TupleVariable:
        return self._non_ssa_version
