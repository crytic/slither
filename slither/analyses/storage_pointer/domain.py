"""
Abstract domain of the storage pointer analysis: sets of access paths.

A storage reference is abstracted by the set of access paths
(`slither.analyses.access_path`) it may denote. Paths are rooted at a state variable
(`StateRoot`), at what a storage parameter of the analyzed function points to
(`ParamRoot`, substituted by callers), at a raw slot assigned in inline assembly
(`SlotRoot`), or nowhere known (`ANY_PATH`, the top element: any storage location).

Steps are struct fields, array/mapping elements and array lengths. Element keys are
symbolic:
- `Const` for a literal or a folded constant;
- `CALLER` for msg.sender;
- `Sym("arg:<function>:<index>")` for a value parameter at function entry, fixed for
  the call frame and substituted by each caller's argument;
- `Opaque(ssa variable)` for any other value: it may equal anything, and is widened to
  `TOP` when a path leaves its function (summaries);
- `TOP` for an unknown key.

Termination: paths are k-limited (`access_path.MAX_DEPTH`) and a set of more than
`MAX_PATHS` paths is widened to its roots (`widen`).
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from slither.analyses.access_path import (
    ANY_PATH,
    ANY_ROOT,
    TOP,
    AccessPath,
    Element,
    Key,
    Opaque,
    ParamRoot,
    Root,
    Step,
    Sym,
)
from slither.core.declarations.function import Function

PathSet = frozenset[AccessPath]
EMPTY: PathSet = frozenset()
ANY: PathSet = frozenset({ANY_PATH})

# Beyond this many paths a set keeps only its roots (each standing for all its locations)
MAX_PATHS = 32

_ARG_PREFIX = "arg:"


def argument_key(function: Function, index: int) -> Sym:
    """Key of the value of parameter `index` of `function` at entry."""
    return Sym(f"{_ARG_PREFIX}{function.canonical_name}:{index}")


def _argument_index(key: Key, function: Function) -> int | None:
    if not isinstance(key, Sym):
        return None
    prefix = f"{_ARG_PREFIX}{function.canonical_name}:"
    if not key.name.startswith(prefix):
        return None
    return int(key.name[len(prefix) :])


def extend(paths: Iterable[AccessPath], step: Step) -> PathSet:
    """The locations at `step` below `paths`. Unknown storage stays unknown."""
    return normalize(ANY_PATH if p.root is ANY_ROOT else p.extend(step) for p in paths)


def _covered(path: AccessPath, truncated: set[tuple[Root, tuple[Step, ...]]]) -> bool:
    """A truncated path stands for every location below it (and at it)."""
    steps = path.steps
    for length in range(len(steps) + 1):
        if path.truncated and length == len(steps):
            return False
        if (path.root, steps[:length]) in truncated:
            return True
    return False


def normalize(paths: Iterable[AccessPath]) -> PathSet:
    """Drop the paths a truncated path covers, then widen."""
    unique = set(paths)
    truncated = {(p.root, p.steps) for p in unique if p.truncated}
    if truncated:
        unique = {p for p in unique if not _covered(p, truncated)}
    return widen(frozenset(unique))


def widen(paths: PathSet) -> PathSet:
    if len(paths) <= MAX_PATHS:
        return paths
    return frozenset(
        ANY_PATH if p.root is ANY_ROOT else AccessPath(p.root, (), True) for p in paths
    )


def map_keys(path: AccessPath, mapping: Callable[[Key], Key]) -> AccessPath:
    steps: list[Step] = []
    changed = False
    for step in path.steps:
        if isinstance(step, Element):
            key = mapping(step.key)
            changed = changed or key != step.key
            steps.append(Element(key))
        else:
            steps.append(step)
    if not changed:
        return path
    return AccessPath(path.root, tuple(steps), path.truncated)


def _exported_key(key: Key) -> Key:
    return TOP if isinstance(key, Opaque) else key


def export(paths: Iterable[AccessPath]) -> PathSet:
    """Paths as seen outside their function: keys local to the frame become unknown."""
    return normalize(map_keys(p, _exported_key) for p in paths)


@dataclass(frozen=True)
class CallBinding:
    """How a call binds the parameters of its callee.

    pointers: storage parameter index -> paths of the argument, in the caller's terms
    keys: value parameter index -> key of the argument, in the caller's terms
    """

    callee: Function
    pointers: Mapping[int, PathSet] = field(default_factory=dict)
    keys: Mapping[int, Key] = field(default_factory=dict)

    def key(self, key: Key) -> Key:
        index = _argument_index(key, self.callee)
        if index is None:
            return key
        return self.keys.get(index, TOP)


def substitute(paths: Iterable[AccessPath], binding: CallBinding) -> PathSet:
    """Callee paths in the caller's terms: parameter roots and keys replaced by the arguments.

    A storage parameter the binding does not know (no argument) is unknown storage.
    """
    result: list[AccessPath] = []
    for path in paths:
        path = map_keys(path, binding.key)
        root = path.root
        if isinstance(root, ParamRoot) and root.function == binding.callee:
            bases = binding.pointers.get(root.index)
            if bases is None:
                result.append(ANY_PATH)
                continue
            result += [ANY_PATH if b.root is ANY_ROOT else path.rebase(b) for b in bases]
        else:
            result.append(path)
    return normalize(result)


def is_strong(paths: PathSet) -> bool:
    """A write through a reference denoting these paths overwrites one known location."""
    if len(paths) != 1:
        return False
    (path,) = paths
    return path.root is not ANY_ROOT and path.is_precise
