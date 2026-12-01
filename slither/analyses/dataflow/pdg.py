"""
Program dependence graph of a function: data and control dependence between CFG nodes.

Data dependence comes from the def-use index (`slither.analyses.dataflow.def_use`): a node
depends on the node defining a value it reads. Merges (block parameters) are looked
through to the definitions they merge; values received at entry (parameters, the state at
entry) have no defining node.

Control dependence comes from post-dominance (Ferrante, Ottenstein and Warren, 1987): Y is
control dependent on X if X has a successor through which Y always runs, and another
through which Y may not run. These are the post-dominance frontiers of the reverse CFG
(Cytron et al., 1991). Nodes that reach no exit (an infinite loop) have no control
dependences.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from slither.analyses.dataflow import def_use
from slither.core.dominators.utils import compute_dominance
from slither.core.variables.variable import Variable
from slither.slithir.utils.ssa_form import BlockParameter, ssa_sequence

if TYPE_CHECKING:
    from slither.core.cfg.node import Node
    from slither.core.declarations import Function


@dataclass(frozen=True)
class DataDependence:
    """target reads value, which source defines."""

    source: "Node"
    target: "Node"
    value: Variable


@dataclass
class ProgramDependenceGraph:
    function: "Function"
    data: list[DataDependence] = field(default_factory=list)
    # Each node's control dependences: the branching nodes deciding whether it runs
    control: dict["Node", list["Node"]] = field(default_factory=dict)


def control_dependence(function: "Function") -> dict["Node", list["Node"]]:
    """The nodes each node of function is control dependent on, by node id."""
    exits = sorted((node for node in function.nodes if not node.sons), key=lambda n: n.node_id)
    postdominance = compute_dominance(exits, lambda node: node.fathers)
    return {
        node: sorted(postdominance.frontier.get(node, ()), key=lambda n: n.node_id)
        for node in sorted(function.nodes, key=lambda n: n.node_id)
    }


def _defining_nodes(function: "Function", value: Variable) -> list["Node"]:
    """The nodes defining value, through merges."""
    found: list[Node] = []
    seen: set[Variable] = set()
    pending = [value]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        step = def_use.definition(function, current)
        if step is None or (isinstance(step, BlockParameter) and step.is_entry):
            continue
        if isinstance(step, BlockParameter):
            pending += [v for v in step.read if isinstance(v, Variable)]
            continue
        if step.node not in found:
            found.append(step.node)
    return found


def data_dependence(function: "Function") -> list[DataDependence]:
    """Each (defining node, reading node, value) of function, once, in node order."""
    found: dict[tuple[int, int, str], DataDependence] = {}
    links = function.ssa_links
    for node in sorted(function.nodes, key=lambda n: n.node_id):
        for step in ssa_sequence(node, links):
            if isinstance(step, BlockParameter):
                continue
            for value in links.read(step):
                if not isinstance(value, Variable):
                    continue
                for source in _defining_nodes(function, value):
                    if source is node:
                        continue
                    key = (source.node_id, node.node_id, str(value))
                    found.setdefault(key, DataDependence(source, node, value))
    return [found[key] for key in sorted(found)]


def program_dependence_graph(function: "Function") -> ProgramDependenceGraph:
    return ProgramDependenceGraph(function, data_dependence(function), control_dependence(function))
