"""Intraprocedural solvers: WTO chaotic iteration and worklist."""

from dataclasses import dataclass

from slither.analyses.dataflow.dependency import DependencyDriver
from slither.analyses.dataflow.dependency_transfer import FunctionDependency
from slither.analyses.dataflow.engine import Strategy, solve
from slither.analyses.dataflow.graph import Direction
from slither.core.cfg.node import Node

from tests.unit.analyses.dataflow.test_wto import LOOPS

INFINITY = float("inf")


@dataclass(frozen=True)
class Steps:
    """Longest number of nodes on a path: an infinite-height lattice that needs widening."""

    value: float

    def join(self, other: "Steps") -> "Steps":
        return Steps(max(self.value, other.value))

    def leq(self, other: "Steps") -> bool:
        return self.value <= other.value

    def widen(self, other: "Steps") -> "Steps":
        return self if other.value <= self.value else Steps(INFINITY)


class CountSteps:
    @property
    def direction(self) -> Direction:
        return Direction.FORWARD

    def boundary(self, root: Node) -> Steps:
        return Steps(0)

    def transfer_node(self, node: Node, state: Steps) -> Steps | None:
        return Steps(state.value + 1)

    def transfer_edge(self, source: Node, target: Node, state: Steps) -> Steps | None:
        return state


def _function(slither):
    return slither.get_contract_from_name("L")[0].get_function_from_signature("loops(uint256)")


def test_widening_terminates_and_strategies_agree(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(LOOPS) as slither:
        function = _function(slither)
        wto = solve(CountSteps(), function, Strategy.WTO)
        worklist = solve(CountSteps(), function, Strategy.WORKLIST)
        assert wto.stats.widenings > 0
        assert worklist.stats.widenings > 0
        for node in wto.graph.nodes:
            assert wto.state_in(node) == worklist.state_in(node)
        assert wto.state_in(function.entry_point) == Steps(0)
        assert any(s is not None and s.value == INFINITY for s in wto.states_in.values())


def test_dependency_fixpoint_is_strategy_independent(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(LOOPS) as slither:
        function = _function(slither)
        driver = DependencyDriver()
        states = {}
        for strategy in (Strategy.WTO, Strategy.WORKLIST):
            analysis = FunctionDependency(function, driver)
            solution = solve(analysis, function, strategy)
            states[strategy] = {n: solution.state_out(n) for n in solution.graph.nodes}
        assert states[Strategy.WTO] == states[Strategy.WORKLIST]
