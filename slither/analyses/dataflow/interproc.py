"""
On-demand interprocedural summaries with bounded call-string contexts.

A client computes a function's summary for a `CallContext`: the last `k` call
sites leading to it (the call string) and an entry abstraction chosen by the client
(for example the abstract values of the arguments). Summaries are computed when a
caller first asks for them and cached.

Recursion is solved by fixpoint iteration: a call that re-enters an active context
reads the current approximation of that context's summary (bottom at first); the
active context is then recomputed until its summary is stable, widening after a few
rounds. Summaries computed while an enclosing recursive context was still unstable
are provisional: they are discarded when that context iterates again and become
final once it stabilizes (the scheme of Tarjan's SCC algorithm).

A function is analysed in at most `max_contexts` distinct contexts; further calls,
and calls that re-enter a function already being analysed, use its general context
(empty call string, `None` entry), which the client must treat as "any caller".

A client may also build contexts itself (`CallContext(entry=...)`) and cut recursion on
its own, with `is_active` and `depth`, when its domain has no finite height under
recursion: the engine then only memoizes, and never re-enters an active context.
"""

from collections.abc import Hashable
from dataclasses import dataclass, field
from typing import Generic, Protocol, TypeVar

from slither.core.declarations.function import Function
from slither.slithir.operations.operation import Operation

S = TypeVar("S")


@dataclass(frozen=True)
class CallContext:
    """Call string (innermost call site last) and the client's entry abstraction."""

    call_string: tuple[Operation, ...] = ()
    entry: Hashable | None = None

    @property
    def is_general(self) -> bool:
        return self.entry is None and not self.call_string


GENERAL = CallContext()


class InterproceduralAnalysis(Protocol[S]):
    def bottom_summary(self, function: Function, context: CallContext) -> S:
        """Approximation used for a recursive call before its summary is known."""
        ...

    def summarize(self, engine: "SummaryEngine[S]", function: Function, context: CallContext) -> S:
        """Analyse `function` in `context`; ask `engine.summary` for callees."""
        ...

    def join_summaries(self, left: S, right: S, widen: bool) -> S: ...


@dataclass
class _Frame:
    key: tuple[Function, CallContext]
    depth: int
    low: int


@dataclass
class EngineStats:
    summaries: int = 0
    recursive_rounds: int = 0
    general_fallbacks: int = 0


@dataclass
class SummaryEngine(Generic[S]):
    analysis: InterproceduralAnalysis[S]
    k: int = 2
    max_contexts: int = 16
    widening_delay: int = 3
    stats: EngineStats = field(default_factory=EngineStats)
    _final: dict[tuple[Function, CallContext], S] = field(default_factory=dict)
    _provisional: dict[tuple[Function, CallContext], tuple[int, S]] = field(default_factory=dict)
    _approx: dict[tuple[Function, CallContext], S] = field(default_factory=dict)
    _stack: list[_Frame] = field(default_factory=list)
    _contexts: dict[Function, set[CallContext]] = field(default_factory=dict)
    _reentered: set[tuple[Function, CallContext]] = field(default_factory=set)

    def callee_context(
        self, caller: CallContext, call_site: Operation, callee: Function, entry: Hashable | None
    ) -> CallContext:
        """Context for analysing `callee` from `call_site` in the caller's `caller` context."""
        if self.k == 0 or entry is None or self.is_active(callee):
            return GENERAL
        call_string = (caller.call_string + (call_site,))[-self.k :]
        context = CallContext(call_string, entry)
        known = self._contexts.setdefault(callee, set())
        if context not in known and len(known) >= self.max_contexts:
            self.stats.general_fallbacks += 1
            return GENERAL
        known.add(context)
        return context

    @property
    def depth(self) -> int:
        """Number of summaries being computed: the nesting of `summary` calls."""
        return len(self._stack)

    def is_active(self, function: Function) -> bool:
        return any(frame.key[0] is function for frame in self._stack)

    def contexts(self, function: Function) -> set[CallContext]:
        return set(self._contexts.get(function, set()))

    def summary(self, function: Function, context: CallContext = GENERAL) -> S:
        key = (function, context)
        if key in self._final:
            return self._final[key]
        if key in self._provisional:
            low, value = self._provisional[key]
            self._lower(low)
            return value
        for frame in self._stack:
            if frame.key == key:
                self._reentered.add(key)
                self._lower(frame.depth)
                if key not in self._approx:
                    self._approx[key] = self.analysis.bottom_summary(function, context)
                return self._approx[key]
        return self._compute(key)

    def _lower(self, depth: int) -> None:
        if self._stack:
            top = self._stack[-1]
            top.low = min(top.low, depth)

    def _compute(self, key: tuple[Function, CallContext]) -> S:
        function, context = key
        depth = len(self._stack)
        frame = _Frame(key, depth, depth)
        self._stack.append(frame)
        rounds = 0
        while True:
            self._reentered.discard(key)
            self.stats.summaries += 1
            result = self.analysis.summarize(self, function, context)
            if key not in self._reentered:
                break
            # The approximation the recursive calls of this round read (bottom at first)
            used = self._approx[key]
            if result == used or self.analysis.join_summaries(used, result, False) == used:
                break
            rounds += 1
            self.stats.recursive_rounds += 1
            self._drop_provisional(depth)
            widen = rounds >= self.widening_delay
            self._approx[key] = self.analysis.join_summaries(used, result, widen)
        self._stack.pop()
        self._approx.pop(key, None)
        self._reentered.discard(key)
        self._settle(key, frame, result)
        return result

    def _settle(self, key: tuple[Function, CallContext], frame: _Frame, value: S) -> None:
        if frame.low < frame.depth:
            self._provisional[key] = (frame.low, value)
            self._lower(frame.low)
            return
        self._final[key] = value
        for other, (low, other_value) in list(self._provisional.items()):
            if low >= frame.depth:
                del self._provisional[other]
                self._final[other] = other_value

    def _drop_provisional(self, depth: int) -> None:
        for other, (low, _) in list(self._provisional.items()):
            if low >= depth:
                del self._provisional[other]
