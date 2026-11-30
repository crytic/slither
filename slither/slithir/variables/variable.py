from slither.core.variables.variable import Variable


class SlithIRVariable(Variable):
    # No slots of its own: LocalIRVariable and StateIRVariable are also a LocalVariable and a
    # StateVariable, and only one base of a class can add slots. The subclasses declare and set
    # _index.
    __slots__ = ()
    _index: int

    @property
    def ssa_name(self) -> str:
        name = self.name
        assert name is not None and name != ""
        return name

    def __str__(self) -> str:
        return self.ssa_name
