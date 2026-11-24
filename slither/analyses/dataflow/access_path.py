"""
Symbolic access paths and the symbolic dependencies used in summaries.

An access path names a location as a root followed by field and index steps, such
as `s.balances[*].amount`. Roots are non-SSA variables (state variables, memory
locals, tuples) or a formal parameter of the analysed function. Index steps keep
constant keys (`[3]`) and abstract every other key as `[*]`. Paths are bounded to
`MAX_DEPTH` steps; a longer path is truncated and then stands for every location
below its prefix.
"""

from dataclasses import dataclass

from slither.core.declarations.function import Function
from slither.core.variables.variable import Variable

MAX_DEPTH = 4
ANY_INDEX = "[*]"


@dataclass(frozen=True)
class ParamRoot:
    """Formal parameter `index` of `function`, used as a path root in summaries."""

    function: Function
    index: int

    @property
    def label(self) -> str:
        params = self.function.parameters
        name = params[self.index].name if self.index < len(params) else f"arg{self.index}"
        return f"{self.function.name}.{name}"


@dataclass(frozen=True)
class AccessPath:
    root: Variable | ParamRoot
    elements: tuple[str, ...] = ()
    truncated: bool = False

    def extend(self, element: str) -> "AccessPath":
        if self.truncated or len(self.elements) >= MAX_DEPTH:
            return AccessPath(self.root, self.elements, True)
        return AccessPath(self.root, self.elements + (element,), False)

    def extend_all(self, elements: tuple[str, ...]) -> "AccessPath":
        path = self
        for element in elements:
            path = path.extend(element)
        return path

    def rebase(self, root: "AccessPath") -> "AccessPath":
        """Replace this path's root by the path `root`."""
        path = root.extend_all(self.elements)
        if self.truncated:
            return AccessPath(path.root, path.elements, True)
        return path

    @property
    def is_precise(self) -> bool:
        """True if the path denotes a single location (strong updates allowed)."""
        return not self.truncated and ANY_INDEX not in self.elements

    def is_prefix_of(self, other: "AccessPath") -> bool:
        if self.root != other.root or len(self.elements) > len(other.elements):
            return False
        return other.elements[: len(self.elements)] == self.elements

    def overlaps(self, other: "AccessPath") -> bool:
        """True if the two paths may denote overlapping storage."""
        if self.root != other.root:
            return False
        for mine, theirs in zip(self.elements, other.elements, strict=False):
            if mine == theirs:
                continue
            if mine.startswith("[") and theirs.startswith("[") and ANY_INDEX in (mine, theirs):
                continue
            return False
        return True

    @property
    def label(self) -> str:
        root = self.root.name if isinstance(self.root, Variable) else self.root.label
        suffix = "".join(self.elements) + ("..." if self.truncated else "")
        return f"{root}{suffix}"


def field_step(name: str) -> str:
    return f".{name}"


def index_step(constant: int | str | None) -> str:
    return ANY_INDEX if constant is None else f"[{constant}]"


@dataclass(frozen=True)
class Formal:
    """The value of formal parameter `index` of `function` (or of a path below it).

    Summaries are parametric: a caller replaces each `Formal` with the dependencies
    of its own argument at the call site.
    """

    function: Function
    index: int
    elements: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return f"{ParamRoot(self.function, self.index).label}{''.join(self.elements)}"


@dataclass(frozen=True)
class StorageRead:
    """The value of a storage location at the start of the transaction."""

    path: AccessPath

    @property
    def label(self) -> str:
        return f"storage({self.path.label})"


Marker = Formal | StorageRead
