from slither.hir.identifier import Identifier


class SuperIdentifier(Identifier):
    __slots__ = ()

    def __str__(self) -> str:
        return "super." + str(self.value)
