"""
The analyses of a compilation unit, computed on demand.

An `Analysis` is a whole-unit computation over the IR the pipeline built
(slither.pipeline): data dependency, value sets, storage points-to, reentrancy summaries.
Each compilation unit has one `AnalysisManager` (`compilation_unit.analyses`) that computes
an analysis on its first request, caches the result and drops it only when asked
(`invalidate`). An analysis requests the analyses it needs from the manager while it
computes, so the order they run in follows from what is used; a cycle is an error.

The model is LLVM's new pass manager without its generality: a result is valid until it
is invalidated, and invalidating it leaves the analyses computed from it alone (nothing
changes the IR once the pipeline ran, except the pipeline's own passes).

Some analyses store their results in the contexts of contracts and functions
(`Context.context`, e.g. the data dependency tables): they name those keys in
`context_keys`, and reading such a key from a context first runs the analysis, so code
reading the context directly needs no request.

Detectors and printers name the analyses they use (`ANALYSES`), which run before them
and are timed apart from them (`--timing`); one they do not name runs on first use.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Generic, TypeVar, cast

from slither.exceptions import SlitherException
from slither.utils.timing import PhaseTimer

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit

T = TypeVar("T")


@dataclass(frozen=True, eq=False)
class Analysis(Generic[T]):
    """A computation over a compilation unit's IR whose result the manager caches.

    name: how --timing and errors name it.
    compute: the computation; it requests what it needs from `compilation_unit.analyses`.
    context_keys: the keys of `Context.context` the computation fills (see the module).
    """

    name: str
    compute: Callable[["SlitherCompilationUnit"], T]
    context_keys: tuple[str, ...] = field(default=())

    def __post_init__(self) -> None:
        for key in self.context_keys:
            known = _PROVIDERS.setdefault(key, self)
            if known is not self:
                raise SlitherException(
                    f"Analyses {known.name} and {self.name} both fill the context key {key}"
                )

    def __repr__(self) -> str:
        return f"Analysis({self.name})"


# The analysis filling each context key
_PROVIDERS: dict[str, Analysis[Any]] = {}


class AnalysisManager:
    """The analyses of one compilation unit: each computed once, on its first request."""

    def __init__(self, compilation_unit: "SlitherCompilationUnit") -> None:
        self._compilation_unit = compilation_unit
        self._results: dict[Analysis[Any], Any] = {}
        # The analyses being computed, innermost last
        self._running: list[Analysis[Any]] = []

    def get(self, analysis: Analysis[T]) -> T:
        """The result of analysis, computed now if it is not cached."""
        if analysis in self._results:
            return cast("T", self._results[analysis])
        if analysis in self._running:
            cycle = " -> ".join(a.name for a in [*self._running, analysis])
            raise SlitherException(f"Cyclic analysis requests: {cycle}")
        self._running.append(analysis)
        try:
            with PhaseTimer.get().phase(f"analysis:{analysis.name}"):
                result = analysis.compute(self._compilation_unit)
        finally:
            self._running.pop()
        self._results[analysis] = result
        return result

    def is_cached(self, analysis: Analysis[Any]) -> bool:
        return analysis in self._results

    def invalidate(self, analysis: Analysis[Any]) -> None:
        """Drop the result of analysis: the next request computes it again."""
        self._results.pop(analysis, None)

    def provide(self, key: str) -> None:
        """Run the analysis filling the context key, if there is one and it is not running
        (while it runs, it reads and writes its keys as plain entries)."""
        analysis = _PROVIDERS.get(key)
        if analysis is not None and analysis not in self._running:
            self.get(analysis)


class AnalysisContext(dict[str, Any]):
    """A context (`Context.context`) whose analysis keys are filled on first read."""

    __slots__ = ("_compilation_unit",)

    def __init__(self, compilation_unit: "SlitherCompilationUnit") -> None:
        super().__init__()
        self._compilation_unit = compilation_unit

    def _provide(self, key: object) -> bool:
        if not isinstance(key, str) or key not in _PROVIDERS:
            return False
        self._compilation_unit.analyses.provide(key)
        return dict.__contains__(self, key)

    def __missing__(self, key: str) -> Any:
        if self._provide(key):
            return dict.__getitem__(self, key)
        raise KeyError(key)

    def __contains__(self, key: object) -> bool:
        return dict.__contains__(self, key) or self._provide(key)

    def get(self, key: object, default: Any = None, /) -> Any:
        if dict.__contains__(self, key) or self._provide(key):
            return dict.__getitem__(self, key)
        return default
