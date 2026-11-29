"""On-demand summaries with call strings and recursion."""

from slither.analyses.dataflow.interproc import GENERAL, CallContext, SummaryEngine
from slither.core.declarations.function import Function
from slither.slithir.operations import InternalCall

CALLS = """
contract C {
    function a(uint n) internal returns (uint) { if (n == 0) return 0; return b(n - 1); }
    function b(uint n) internal returns (uint) { return a(n) + d(); }
    function c(uint n) public returns (uint) { return a(n); }
    function d() internal pure returns (uint) { return 1; }
}
"""


class Reachable:
    """Summary of a function: the names of the functions it may call, transitively."""

    def __init__(self) -> None:
        self.calls = 0
        self.bottoms = 0

    def bottom_summary(self, function: Function, context: CallContext) -> frozenset[str]:
        self.bottoms += 1
        return frozenset()

    def join_summaries(self, left: frozenset[str], right: frozenset[str], widen: bool):
        return left | right

    def summarize(self, engine, function: Function, context: CallContext) -> frozenset[str]:
        self.calls += 1
        result: set[str] = set()
        for node in function.nodes:
            for ir in node.irs_ssa:
                if isinstance(ir, InternalCall) and isinstance(ir.function, Function):
                    callee = ir.function
                    result.add(callee.name)
                    nested = engine.callee_context(context, ir, callee, entry=context.entry)
                    result |= engine.summary(callee, nested)
        return frozenset(result)


def test_recursive_summaries(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(CALLS) as slither:
        contract = slither.get_contract_from_name("C")[0]
        analysis = Reachable()
        engine = SummaryEngine(analysis, k=0)
        c = contract.get_function_from_signature("c(uint256)")
        a = contract.get_function_from_signature("a(uint256)")
        assert engine.summary(c) == {"a", "b", "d"}
        assert engine.summary(a) == {"a", "b", "d"}
        assert engine.stats.recursive_rounds >= 1
        calls = analysis.calls
        engine.summary(a)
        assert analysis.calls == calls, "final summaries are cached"


def test_call_strings_are_bounded(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(CALLS) as slither:
        contract = slither.get_contract_from_name("C")[0]
        engine = SummaryEngine(Reachable(), k=1, max_contexts=1)
        c = contract.get_function_from_signature("c(uint256)")
        d = contract.get_function_from_signature("d()")
        sites = [ir for n in c.nodes for ir in n.irs_ssa if isinstance(ir, InternalCall)]
        first = engine.callee_context(CallContext((), "entry"), sites[0], d, "x")
        assert first.call_string == (sites[0],)
        assert engine.callee_context(first, sites[0], d, "y") == GENERAL
        assert engine.stats.general_fallbacks == 1
        assert engine.callee_context(first, sites[0], d, None) == GENERAL


def test_bottom_is_only_built_for_recursive_calls(slither_from_solidity_source) -> None:
    """Clients whose bottom is costly (an over-approximation) pay for it only on recursion."""
    with slither_from_solidity_source(CALLS) as slither:
        contract = slither.get_contract_from_name("C")[0]
        analysis = Reachable()
        engine = SummaryEngine(analysis, k=0)
        engine.summary(contract.get_function_from_signature("d()"))
        assert analysis.bottoms == 0
        engine.summary(contract.get_function_from_signature("c(uint256)"))
        assert analysis.bottoms == 1


class Clamped:
    """Summary F(x) = min(x + 1, 5) of a recursive function; widening jumps to 100.

    The widened approximation is above the fixpoint, so the next round returns a
    smaller summary than the one its recursive calls read.
    """

    def __init__(self) -> None:
        self.rounds = 0

    def bottom_summary(self, function: Function, context: CallContext) -> int:
        return 0

    def join_summaries(self, left: int, right: int, widen: bool) -> int:
        return 100 if widen else max(left, right)

    def summarize(self, engine, function: Function, context: CallContext) -> int:
        self.rounds += 1
        assert self.rounds < 20, "the recursive summary did not stabilize"
        return min(engine.summary(function, context) + 1, 5)


def test_recursion_stops_below_a_widened_approximation(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(CALLS) as slither:
        contract = slither.get_contract_from_name("C")[0]
        engine = SummaryEngine(Clamped(), k=0)
        assert engine.summary(contract.get_function_from_signature("a(uint256)")) == 5


CHAIN = """
contract C {
    function root() public returns (uint) { return middle(); }
    function middle() internal returns (uint) { return leaf(); }
    function leaf() internal pure returns (uint) { return 1; }
}
"""


class DepthLimited:
    """Summarizes calls up to a fixed stack depth, deeper calls are cut (depend on the root)."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.calls = 0

    def bottom_summary(self, function: Function, context: CallContext) -> int:
        return 0

    def join_summaries(self, left: int, right: int, widen: bool) -> int:
        return max(left, right)

    def summarize(self, engine, function: Function, context: CallContext) -> int:
        self.calls += 1
        depth = 1
        for node in function.nodes:
            for ir in node.irs:
                if isinstance(ir, InternalCall) and isinstance(ir.function, Function):
                    if engine.depth >= self.limit:
                        engine.depend_on(0)
                        continue
                    depth = max(depth, 1 + engine.summary(ir.function))
        return depth


def test_summaries_depending_on_a_cut_are_not_published(slither_from_solidity_source) -> None:
    """middle, cut at the depth limit below root, would be wrong for a caller asking first."""
    with slither_from_solidity_source(CHAIN) as slither:
        contract = slither.get_contract_from_name("C")[0]
        root = contract.get_function_from_signature("root()")
        middle = contract.get_function_from_signature("middle()")
        engine = SummaryEngine(DepthLimited(limit=2), k=0)
        assert engine.summary(root) == 2
        assert engine.summary(middle) == 2, "middle is summarized again from its own root"
