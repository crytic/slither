"""
Weak topological ordering (Bourdoncle, "Efficient chaotic iteration strategies
with widenings", 1993).

A WTO is a hierarchical ordering of the nodes: a component is a loop whose head is
the widening point and whose body is itself a WTO. Iterating components innermost
first (the recursive strategy) stabilizes each loop before its successors run.
The construction is iterative so that large functions do not hit Python's
recursion limit.
"""

from collections.abc import Callable, Generator, Iterable, Sequence
from dataclasses import dataclass, field
from typing import TypeAlias, Union


from slither.core.cfg.node import Node


@dataclass
class Component:
    """A strongly connected component with its head (the widening point)."""

    head: Node
    body: list["WtoElement"] = field(default_factory=list)


WtoElement: TypeAlias = Union[Node, "Component"]


_Visit: TypeAlias = Generator["_Visit", int, int]


class _Builder:
    def __init__(self, successors: Callable[[Node], Iterable[Node]]) -> None:
        self._successors = successors
        self._dfn: dict[Node, int] = {}
        self._stack: list[Node] = []
        self._num = 0

    def _depth(self, node: Node) -> int:
        return self._dfn.get(node, 0)

    def visit(self, vertex: Node, partition: list[WtoElement]) -> _Visit:
        self._stack.append(vertex)
        self._num += 1
        self._dfn[vertex] = self._num
        head = self._num
        loop = False
        for succ in self._successors(vertex):
            if self._depth(succ) == 0:
                minimum = yield self.visit(succ, partition)
            else:
                minimum = self._depth(succ)
            if minimum <= head:
                head = minimum
                loop = True
        if head == self._dfn[vertex]:
            self._dfn[vertex] = _INFINITY
            element = self._stack.pop()
            if loop:
                yield self.component(vertex, element, partition)
            else:
                partition.insert(0, vertex)
        return head

    def component(self, vertex: Node, element: Node, partition: list[WtoElement]) -> _Visit:
        """Close the loop headed by `vertex` and order its body."""
        while element is not vertex:
            self._dfn[element] = 0
            element = self._stack.pop()
        component = Component(vertex)
        for succ in self._successors(vertex):
            if self._depth(succ) == 0:
                yield self.visit(succ, component.body)
        partition.insert(0, component)
        return 0


_INFINITY = 1 << 62


def _run(generator: _Visit) -> int:
    """Drive nested generators without native recursion."""
    stack: list[_Visit] = [generator]
    value: int | None = None
    result = 0
    while stack:
        try:
            child = stack[-1].send(value) if value is not None else next(stack[-1])
        except StopIteration as stop:
            stack.pop()
            returned = stop.value
            if not isinstance(returned, int):
                raise TypeError(f"WTO visit returned {returned!r}")
            result = returned
            value = returned
            continue
        stack.append(child)
        value = None
    return result


def build_wto(
    roots: Sequence[Node], successors: Callable[[Node], Iterable[Node]]
) -> list[WtoElement]:
    """Return the WTO of the nodes reachable from `roots`."""
    builder = _Builder(successors)
    partition: list[WtoElement] = []
    for root in reversed(roots):
        if builder._depth(root) == 0:
            _run(builder.visit(root, partition))
    return partition


def heads(elements: Iterable[WtoElement]) -> set[Node]:
    """All component heads (widening points) of a WTO."""
    result: set[Node] = set()
    pending = list(elements)
    while pending:
        element = pending.pop()
        if isinstance(element, Component):
            result.add(element.head)
            pending.extend(element.body)
    return result


def flatten(elements: Iterable[WtoElement]) -> list[Node]:
    """Nodes of a WTO in order (heads before their bodies)."""
    result: list[Node] = []
    pending = list(reversed(list(elements)))
    while pending:
        element = pending.pop()
        if isinstance(element, Component):
            result.append(element.head)
            pending.extend(reversed(element.body))
        else:
            result.append(element)
    return result
