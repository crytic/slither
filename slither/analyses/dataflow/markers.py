"""
Symbolic dependencies used in data dependency summaries.

A summary is parametric: a caller replaces each `Formal` with the dependencies of its
own argument at the call site. A `StorageRead` stands for the content of a storage
location at the start of the transaction, resolved over the functions of a contract.
"""

from dataclasses import dataclass

from slither.analyses.access_path import AccessPath, ParamRoot, Step
from slither.core.declarations.function import Function


@dataclass(frozen=True)
class Formal:
    """The value of formal parameter `index` of `function` (or of a path below it)."""

    function: Function
    index: int
    steps: tuple[Step, ...] = ()

    def __str__(self) -> str:
        return str(AccessPath(ParamRoot(self.function, self.index), self.steps))


@dataclass(frozen=True)
class StorageRead:
    """The value of a storage location at the start of the transaction."""

    path: AccessPath

    def __str__(self) -> str:
        return f"storage({self.path})"
