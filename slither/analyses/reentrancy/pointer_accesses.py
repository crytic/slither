"""What the nodes a binding runs access through storage pointers, in the binding's contract.

The read and write sets of a node (`Node.state_variables_read/written`) are the state
variables its operations name, then those it accesses through storage pointers: what a storage
parameter refers to comes from the callers in the binding's contract, and so do the variables
a node writes only through the storage parameters
(`node_state_variables_written_through_parameters`). Bindings of one declaration that differ
only there share a body (slither.analyses.binding_classes): the effect summary of a binding
takes these accesses from its entry (EffectEntry.pointers) instead of from the nodes of the
body it runs. The calls of a shared body reach the bindings of the contract the body was
taken from: a callee's accesses are those of the caller's table, which covers every node
the caller runs, at the callee's nodes.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from slither.analyses.storage_pointer import node_state_variables_written_through_parameters
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import Index, Length, Member
from slither.slithir.variables.reference import ReferenceVariable

# A node, by its declaration and id
NodeKey = tuple[Function, int]


@dataclass(frozen=True)
class NodeAccesses:
    """What a node reads and writes beyond the state variables its operations name, in the
    order of its write set, and what it writes only through the storage parameters."""

    reads: frozenset[StateVariable] = frozenset()
    writes: tuple[StateVariable, ...] = ()
    through_parameters: frozenset[StateVariable] = frozenset()


_NONE = NodeAccesses()


@dataclass(frozen=True)
class PointerAccesses:
    """The NodeAccesses of the nodes a binding runs, keyed by their declaration's node."""

    accesses: frozenset[tuple[NodeKey, NodeAccesses]] = frozenset()
    _by_node: dict[NodeKey, NodeAccesses] = field(
        default_factory=dict, compare=False, hash=False, repr=False
    )

    def __post_init__(self) -> None:
        self._by_node.update(self.accesses)

    def restricted(self, keys: frozenset[NodeKey]) -> "PointerAccesses":
        """The accesses of the nodes among keys."""
        return PointerAccesses(frozenset(a for a in self.accesses if a[0] in keys))

    def of(self, node: Node) -> NodeAccesses:
        return self._by_node.get(node_key(node), _NONE)

    def written(self, node: Node) -> list[StateVariable]:
        """The write set of node in the binding."""
        return [*named_writes(node), *self.of(node).writes]

    def read(self, node: Node) -> set[StateVariable]:
        """The read set of node in the binding."""
        return named_reads(node) | self.of(node).reads


NO_POINTER_ACCESSES = PointerAccesses()


def node_key(node: Node) -> NodeKey:
    function = node.function
    declaration = function.function if isinstance(function, FunctionContract) else function
    return declaration, node.node_id


def run_nodes(functions: list[Function]) -> list[tuple[Function, Node]]:
    """The nodes functions (bindings of one contract) run, through their internal calls and
    modifiers, with the binding each runs in."""
    return [pair for function in functions for pair in function.all_bound_nodes()]


def pointer_accesses(
    functions: list[Function], computed: dict[tuple[Function, Node], NodeAccesses]
) -> PointerAccesses:
    """The accesses of the nodes functions (bindings of one contract) run; computed holds
    the accesses of each node in each binding already computed (shared callees)."""
    accesses: dict[NodeKey, NodeAccesses] = {}
    for binding, node in run_nodes(functions):
        found = computed.get((binding, node))
        if found is None:
            found = _node_accesses(binding, node)
            computed[(binding, node)] = found
        if found != _NONE:
            accesses[node_key(node)] = found
    return PointerAccesses(frozenset(accesses.items()))


def _node_accesses(binding: Function, node: Node) -> NodeAccesses:
    named = named_writes(node)
    # The read and write sets of a shared node are those of every binding of its body: keep
    # the state variables of the binding's contract
    own = _contract_state(binding)
    writes = tuple(v for v in node.state_variables_written if v not in named and own(v))
    reads = frozenset(v for v in node.state_variables_read if own(v)) - named_reads(node)
    through = (
        node_state_variables_written_through_parameters(binding, node)
        if node.state_variables_written
        else frozenset()
    )
    return NodeAccesses(reads, writes, through)


def _contract_state(binding: Function) -> Callable[[StateVariable], bool]:
    # A library function (or a top level one) runs on the storage of its callers
    if not isinstance(binding, FunctionContract) or binding.contract.is_library:
        return lambda _: True
    variables = set(binding.contract.state_variables)
    return lambda variable: variable in variables


def named_writes(node: Node) -> list[StateVariable]:
    """The state variables the operations of node write by name (Node._find_read_write_call)."""
    named: dict[StateVariable, None] = {}
    for ir in node.irs:
        if isinstance(ir, (Index, Member, Length)):
            continue
        variable = ir.lvalue
        if isinstance(variable, ReferenceVariable):
            variable = variable.points_to_origin
        if isinstance(variable, StateVariable):
            named[variable] = None
    return list(named)


def named_reads(node: Node) -> set[StateVariable]:
    """The state variables the operations of node read by name (Node._find_read_write_call)."""
    named: set[StateVariable] = set()
    for ir in node.irs:
        if isinstance(ir, Member):
            operands: list[object] = [ir.variable_left]
        elif isinstance(ir, Index):
            operands = [ir.variable_right]
        else:
            operands = list(ir.read)
        for operand in operands:
            if isinstance(operand, ReferenceVariable):
                operand = operand.points_to_origin
            if isinstance(operand, StateVariable):
                named.add(operand)
    return named
