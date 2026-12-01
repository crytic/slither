from typing import TYPE_CHECKING

from slither.slithir.variables.variable import SlithIRVariable

if TYPE_CHECKING:
    from slither.core.cfg.node import Node


class TupleVariable(SlithIRVariable):
    __slots__ = ("_index", "_node")

    def __init__(self, node: "Node", index: int | None = None) -> None:
        super().__init__()
        if index is None:
            self._index = node.compilation_unit.counter_slithir_tuple
            node.compilation_unit.counter_slithir_tuple += 1
        else:
            self._index = index

        self._node = node

    @property
    def node(self) -> "Node":
        return self._node

    @property
    def index(self):
        return self._index

    @index.setter
    def index(self, idx):
        self._index = idx

    @property
    def name(self) -> str:
        return f"TUPLE_{self.index}"

    @name.setter
    def name(self, name: str) -> None:
        # The name is derived from the index
        raise AttributeError(f"Cannot set the name of {type(self).__name__}")

    def __str__(self) -> str:
        return self.name
