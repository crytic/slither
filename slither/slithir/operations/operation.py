import abc
from collections.abc import Sequence
from typing import Any, TYPE_CHECKING, TypeVar
from slither.core.context.context import Context
from slither.core.expressions.expression import Expression
from slither.core.source_mapping.source_mapping import SourceMapping

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.core.cfg.node import Node

_T = TypeVar("_T")


class AbstractOperation(abc.ABC):
    @property
    @abc.abstractmethod
    def read(self) -> Sequence[SourceMapping]:
        """
        Return the list of variables READ
        """
        pass

    @property
    @abc.abstractmethod
    def used(self) -> list[SourceMapping | None]:
        """
        Return the list of variables used
        """
        pass


class Operation(Context, AbstractOperation):
    def __init__(self) -> None:
        super().__init__()
        self._node: Node | None = None
        self._expression: Expression | None = None

    def set_node(self, node: "Node") -> None:
        self._node = node

    @property
    def node(self) -> "Node":
        assert self._node
        return self._node

    @property
    def compilation_unit(self) -> "SlitherCompilationUnit":
        return self.node.compilation_unit

    @property
    def used(self) -> list[SourceMapping | None]:
        """
        By default used is all the variables read
        """
        return list(self.read)

    # if array inside the parameters
    @staticmethod
    def _unroll(l: "Sequence[_T | list[Any]]") -> list[_T]:
        ret: list[_T] = []
        for x in l:
            if isinstance(x, list):
                nested: list[Any] = x
                ret += Operation._unroll(nested)
            else:
                ret.append(x)
        return ret

    def set_expression(self, expression: Expression | None) -> None:
        self._expression = expression

    @property
    def expression(self) -> Expression | None:
        return self._expression
