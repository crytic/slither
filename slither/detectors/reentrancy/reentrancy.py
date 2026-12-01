""" "
Re-entrancy detection

Based on heuristics, it may lead to FP and FN
Iterate over all the nodes of the graph until reaching a fixpoint
"""

from collections import defaultdict
from typing import TypeVar

from slither.analyses.storage_pointer import STORAGE_POINTERS
from slither.analyses.storage_pointer import call_state_variable_nodes
from slither.core.cfg.node import NodeType, Node
from slither.core.declarations import Function, Contract
from slither.core.declarations.binding import CallKind
from slither.core.expressions import UnaryOperation, UnaryOperationType
from slither.core.variables.variable import Variable
from slither.detectors.abstract_detector import AbstractDetector
from slither.slithir.operations import (
    Call,
    EventCall,
    HighLevelCall,
    InternalCall,
    LibraryCall,
    Operation,
)
from slither.slithir.utils.try_catch import try_call
from slither.utils.output import Output


_K = TypeVar("_K")
_V = TypeVar("_V")

# A high level call reading a custom value (e.g. balanceOf), or an internal call to a function
# containing such a high level call
CustomCall = HighLevelCall | InternalCall


def union_dict(d1: dict[_K, set[_V]], d2: dict[_K, set[_V]]) -> defaultdict[_K, set[_V]]:
    d3 = {k: d1.get(k, set()) | d2.get(k, set()) for k in set(list(d1.keys()) + list(d2.keys()))}
    return defaultdict(set, d3)


def dict_are_equal(d1: dict[_K, set[_V]], d2: dict[_K, set[_V]]) -> bool:
    if set(d1.keys()) != set(d2.keys()):
        return False
    return all(set(d1[k]) == set(d2[k]) for k in d1)


def is_subset(
    new_info: dict[_K, set[_V]],
    old_info: dict[_K, set[_V]],
) -> bool:
    for k in new_info:
        if k not in old_info:
            return False
        if not new_info[k].issubset(old_info[k]):
            return False
    return True


class AbstractState:
    def __init__(self) -> None:
        # send_eth returns the list of calls sending value
        # calls returns the list of calls that can callback
        # read returns the variable read
        # read_prior_calls returns the variable read prior a call
        self._send_eth: dict[Node, set[Node]] = defaultdict(set)
        self._calls: dict[Node, set[Node]] = defaultdict(set)
        self._reads: dict[Variable, set[Node]] = defaultdict(set)
        self._reads_prior_calls: dict[Node, set[Variable]] = defaultdict(set)
        self._high_level_custom_calls: dict[CustomCall, set[Node]] = defaultdict(set)
        self._high_level_custom_calls_prior_calls: dict[Node, set[CustomCall]] = defaultdict(set)
        self._events: dict[EventCall, set[Node]] = defaultdict(set)
        self._written: dict[Variable, set[Node]] = defaultdict(set)

    @property
    def send_eth(self) -> dict[Node, set[Node]]:
        """
        Return the list of calls sending value
        :return:
        """
        return self._send_eth

    @property
    def calls(self) -> dict[Node, set[Node]]:
        """
        Return the list of calls that can callback
        :return:
        """
        return self._calls

    @property
    def reads(self) -> dict[Variable, set[Node]]:
        """
        Return of variables that are read
        :return:
        """
        return self._reads

    @property
    def written(self) -> dict[Variable, set[Node]]:
        """
        Return of variables that are written
        :return:
        """
        return self._written

    @property
    def reads_prior_calls(self) -> dict[Node, set[Variable]]:
        """
        Return the dictionary node -> variables read before any call
        :return:
        """
        return self._reads_prior_calls

    @property
    def high_level_custom_calls(self) -> dict[CustomCall, set[Node]]:
        """
        Return the dictionary HighLevelCall (or InternalCall containing it) -> Node call
        :return:
        """
        return self._high_level_custom_calls

    @property
    def high_level_custom_calls_prior_calls(self) -> dict[Node, set[CustomCall]]:
        """
        Return the dictionary Node -> HighLevelCall before any call
        :return:
        """
        return self._high_level_custom_calls_prior_calls

    @property
    def events(self) -> dict[EventCall, set[Node]]:
        """
        Return the list of events
        :return:
        """
        return self._events

    def merge_fathers(self, node: Node, skip_father: Node | None, detector: "Reentrancy") -> None:
        for father in node.fathers:
            if detector.KEY in father.context:
                self._send_eth = union_dict(
                    self._send_eth,
                    {
                        key: values
                        for key, values in father.context[detector.KEY].send_eth.items()
                        if key != skip_father
                    },
                )
                self._calls = union_dict(
                    self._calls,
                    {
                        key: values
                        for key, values in father.context[detector.KEY].calls.items()
                        if key != skip_father
                    },
                )
                self._reads = union_dict(self._reads, father.context[detector.KEY].reads)
                self._reads_prior_calls = union_dict(
                    self.reads_prior_calls,
                    father.context[detector.KEY].reads_prior_calls,
                )
                self._high_level_custom_calls = union_dict(
                    self._high_level_custom_calls,
                    father.context[detector.KEY].high_level_custom_calls,
                )
                self._high_level_custom_calls_prior_calls = union_dict(
                    self.high_level_custom_calls_prior_calls,
                    father.context[detector.KEY].high_level_custom_calls_prior_calls,
                )

    def analyze_node(self, node: Node, detector: "Reentrancy") -> bool:
        state_vars_read: dict[Variable, set[Node]] = defaultdict(
            set, {v: {node} for v in node.state_variables_read}
        )

        # All the state variables written
        state_vars_written: dict[Variable, set[Node]] = defaultdict(
            set, {v: {node} for v in node.state_variables_written}
        )
        slithir_operations = _add_callee_accesses(node, state_vars_read, state_vars_written)

        contains_call = False

        self._written = state_vars_written
        for ir in node.irs + slithir_operations:
            if detector.can_callback(ir):
                self._calls[node] |= {ir.node}
                self._reads_prior_calls[node] = set(
                    self._reads_prior_calls.get(node, set())
                    | set(node.context[detector.KEY].reads.keys())
                    | set(state_vars_read.keys())
                )
                self._high_level_custom_calls_prior_calls[node] = set(
                    self._high_level_custom_calls_prior_calls.get(node, set())
                    | node.context[detector.KEY].high_level_custom_calls.keys()
                )
                contains_call = True

            if detector.can_send_eth(ir):
                self._send_eth[node] |= {ir.node}

            if isinstance(ir, EventCall):
                self._events[ir] |= {ir.node, node}

        for ir in node.irs:
            if isinstance(ir, HighLevelCall) and detector.custom_read_high_level_call(ir):
                self._high_level_custom_calls[ir].add(node)
            if isinstance(ir, InternalCall) and _makes_custom_call(ir.function, detector):
                self._high_level_custom_calls[ir].add(node)

        self._reads = union_dict(self._reads, state_vars_read)

        return contains_call

    def add(self, fathers: "AbstractState") -> None:
        self._send_eth = union_dict(self._send_eth, fathers.send_eth)
        self._calls = union_dict(self._calls, fathers.calls)
        self._reads = union_dict(self._reads, fathers.reads)
        self._reads_prior_calls = union_dict(self._reads_prior_calls, fathers.reads_prior_calls)
        self._high_level_custom_calls = union_dict(
            self._high_level_custom_calls, fathers.high_level_custom_calls
        )
        self._high_level_custom_calls_prior_calls = union_dict(
            self._high_level_custom_calls_prior_calls, fathers.high_level_custom_calls_prior_calls
        )

    def does_not_bring_new_info(self, new_info: "AbstractState") -> bool:
        if is_subset(new_info.calls, self.calls):
            if is_subset(new_info.send_eth, self.send_eth):
                if is_subset(new_info.reads, self.reads):
                    if is_subset(new_info.high_level_custom_calls, self.high_level_custom_calls):
                        if dict_are_equal(new_info.reads_prior_calls, self.reads_prior_calls):
                            if dict_are_equal(
                                new_info.high_level_custom_calls_prior_calls,
                                self.high_level_custom_calls_prior_calls,
                            ):
                                return True
        return False


def _add_callee_accesses(
    node: Node, reads: dict[Variable, set[Node]], writes: dict[Variable, set[Node]]
) -> list[Operation]:
    """Add the state variables accessed in the node's internal and library calls to reads and
    writes, and return the operations of the callees."""
    operations: list[Operation] = []
    binding = node.function
    calls = binding.calls_at(node)
    # Internal calls first, then library calls
    inline = [c for c in calls if c.kind is CallKind.INTERNAL]
    inline += [c for c in calls if c.kind is CallKind.LIBRARY]
    for call in inline:
        ir = call.operation
        function = call.inline_callee
        if function is None or not isinstance(ir, (InternalCall, LibraryCall)):
            continue
        callee_reads, callee_writes = call_state_variable_nodes(binding, ir)
        for read, read_nodes in callee_reads.items():
            reads[read] |= read_nodes
        for write, write_nodes in callee_writes.items():
            writes[write] |= write_nodes
        operations += function.all_slithir_operations()
    return operations


def _makes_custom_call(function: object, detector: "Reentrancy") -> bool:
    return isinstance(function, Function) and any(
        isinstance(ir, HighLevelCall) and detector.custom_read_high_level_call(ir)
        for ir in function.all_slithir_operations()
    )


def _filter_if(node: Node) -> bool:
    """
    Check if the node is a conditional node where
    there is an external call checked
    Heuristic:
        - The call is a IF node
        - It contains a, external call
        - The condition is the negation (!)

    This will work only on naive implementation
    """
    expression = node.expression
    return isinstance(expression, UnaryOperation) and expression.type == UnaryOperationType.BANG


class Reentrancy(AbstractDetector):
    ANALYSES = (STORAGE_POINTERS,)
    KEY = "REENTRANCY"

    # can_callback and can_send_eth are static method
    # allowing inherited classes to define different behaviors
    # For example reentrancy_no_gas consider Send and Transfer as reentrant functions
    @staticmethod
    def can_callback(ir: Operation) -> bool:
        """
        Detect if the node contains a call that can
        be used to re-entrance

        Consider as valid target:
        - low level call
        - high level call


        """
        return isinstance(ir, Call) and ir.can_reenter()

    @staticmethod
    def can_send_eth(ir: Operation) -> bool:
        """
        Detect if the node can send eth
        """
        return isinstance(ir, Call) and ir.can_send_eth()

    @staticmethod
    def custom_read_high_level_call(_: HighLevelCall, /) -> bool:
        """
        Allow to detect custom HighLevelCall, a reentrancy detector should override this if needed
        """
        return False

    def _only_try_call_has_effects(self, try_node: Node) -> bool:
        """
        Return true if the try call is the only operation of the TRY node that can reenter or
        send ether (the arguments of the call may contain other calls)
        """
        call = try_call(try_node)
        operations = list(try_node.irs)
        for internal_call in try_node.internal_calls:
            if isinstance(internal_call.function, Function):
                operations += internal_call.function.all_slithir_operations()
        return all(
            ir is call or not (self.can_callback(ir) or self.can_send_eth(ir)) for ir in operations
        )

    def _explore_try_catch_clauses(self, node: Node) -> list[Node]:
        """
        A catch clause is entered only when the try call reverted, which also reverted every
        reentrant call made during it: explore the catch clauses without the calls of the TRY node.
        Return the sons left to explore.
        """
        catch_clauses = node.sons_try_catch
        if not catch_clauses or not self._only_try_call_has_effects(node):
            return node.sons
        for son in catch_clauses:
            self._explore(son, skip_father=node)
        return [son for son in node.sons if son not in catch_clauses]

    def _explore(self, node: Node | None, skip_father: Node | None = None) -> None:
        """
        Explore the CFG and look for re-entrancy
        Heuristic: There is a re-entrancy if a state variable is written
                    after an external call

        node.context will contains the external calls executed
        It contains the calls executed in father nodes

        if node.context is not empty, and variables are written, a re-entrancy is possible
        """
        if node is None:
            return

        fathers_context = AbstractState()
        fathers_context.merge_fathers(node, skip_father, self)

        # Exclude path that dont bring further information
        if node in self.visited_all_paths:
            if self.visited_all_paths[node].does_not_bring_new_info(fathers_context):
                return
        else:
            self.visited_all_paths[node] = AbstractState()

        self.visited_all_paths[node].add(fathers_context)

        node.context[self.KEY] = fathers_context

        contains_call = fathers_context.analyze_node(node, self)
        node.context[self.KEY] = fathers_context

        sons = self._explore_try_catch_clauses(node)
        if contains_call and node.type in [NodeType.IF, NodeType.IFLOOP]:
            if _filter_if(node):
                son = sons[0]
                self._explore(son, skip_father=node)
                sons = sons[1:]
            else:
                son = sons[1]
                self._explore(son, skip_father=node)
                sons = [sons[0]]

        for son in sons:
            self._explore(son)

    def detect_reentrancy(self, contract: Contract) -> None:
        for function in contract.functions_and_modifiers_declared:
            if not function.is_constructor:
                if function.is_implemented:
                    if self.KEY in function.context:
                        continue
                    self._explore(function.entry_point)
                    function.context[self.KEY] = True

    def _detect(self) -> list[Output]:
        """"""
        # if a node was already visited by another path
        # we will only explore it if the traversal brings
        # new variables written
        # This speedup the exploration through a light fixpoint
        # Its particular useful on 'complex' functions with several loops and conditions
        self.visited_all_paths = {}

        for c in self.contracts:
            self.detect_reentrancy(c)

        return []
