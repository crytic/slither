from slither.core.expressions.identifier import Identifier


class SelfIdentifier(Identifier):
    __slots__ = ()

    def __str__(self) -> str:
        return "self." + str(self.value)
