"""
Module detecting dangerous strict equality

"""

from collections.abc import Sequence
from typing import TypeGuard

from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.analyses.dataflow.explain import Flow, FlowRules, explain
from slither.analyses.data_dependency.data_dependency import (
    LocalDependency,
    dependency_in_function,
)
from slither.core.declarations import Function
from slither.core.declarations.binding import CallKind
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    HighLevelCall,
    InternalCall,
    Return,
    SolidityCall,
    TypeConversion,
)
from slither.slithir.variables import Constant, ReferenceVariable, StateIRVariable

from slither.core.solidity_types import MappingType, ElementaryType
from slither.core.solidity_types.type import Type
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.variables.variable import Variable

from slither.core.variables.state_variable import StateVariable
from slither.core.declarations.solidity_variables import (
    SolidityVariable,
    SolidityVariableComposed,
    SolidityFunction,
)
from slither.core.cfg.node import Node
from slither.core.declarations.contract import Contract
from slither.core.declarations.function_contract import FunctionContract
from slither.slithir.operations.operation import Operation
from slither.utils.output import JsonDict, Output, add_flow
from slither.utils.type import is_underlying_type_address


def _is_balance_of(called: object) -> bool:
    """A balanceOf(address) function, or a public balanceOf mapping(address => uint256)"""
    if isinstance(called, Function):
        return called.full_name == "balanceOf(address)"
    return (
        isinstance(called, StateVariable)
        and isinstance(called.type, MappingType)
        and called.name == "balanceOf"
        and called.type.type_from == ElementaryType("address")
        and called.type.type_to == ElementaryType("uint256")
    )


def _reads_balance(ir: Operation) -> bool:
    if isinstance(ir, SolidityCall):
        return ir.function == SolidityFunction("balance(address)")
    if not isinstance(ir, HighLevelCall):
        return False
    return _is_balance_of(ir.called_function or ir.called_getter)


# A tainted comparison and the call sites passing its tainted arguments (none when the
# function reads the taint itself)
Comparison = tuple[Node, tuple[Node, ...]]


def _is_zero(value: object) -> bool:
    return isinstance(value, Constant) and value.value == 0


def _is_storage_value(function: Function, value: object, depth: int = 3) -> bool:
    """Whether the SSA value is read from storage: a state variable or an element of one, a
    copy or conversion of such a read, or what an internal call returning only such reads
    returns (up to depth calls deep)."""
    if isinstance(value, StateIRVariable):
        return True
    if isinstance(value, ReferenceVariable) and isinstance(value.points_to_origin, StateVariable):
        return True
    if not isinstance(value, Variable):
        return False
    step = function.ssa_definition(value)
    if isinstance(step, Assignment):
        return _is_storage_value(function, step.rvalue, depth)
    if isinstance(step, TypeConversion):
        return _is_storage_value(function, step.variable, depth)
    if isinstance(step, InternalCall) and isinstance(step.function, Function) and depth > 0:
        callee = step.function
        returned = [v for node in callee.nodes for ir in node.irs_ssa_of(Return) for v in ir.values]
        return bool(returned) and all(_is_storage_value(callee, v, depth - 1) for v in returned)
    return False


def _is_unset_check(function: Function, ir: Binary) -> bool:
    """`x == 0` where x is read from storage: 0 is the default of storage, the marker of a
    value never set (a deadline, an id), not a value an attacker steers the comparison
    away from"""
    left, right = ir.variable_left, ir.variable_right
    if _is_zero(right):
        return _is_storage_value(function, left)
    if _is_zero(left):
        return _is_storage_value(function, right)
    return False


def _reached_by_state_changes(functions: list[Function]) -> set[Function]:
    """The functions that may run in a call changing the state: those that are not view or
    pure, and the functions and modifiers they call, transitively."""
    changing = [f for f in functions if not (f.view or f.pure)]
    reached: set[Function] = set(changing)
    for function in changing:
        for call in function.all_calls():
            inline = call.kind is CallKind.INTERNAL or call.kind is CallKind.LIBRARY
            if inline and isinstance(call.target, Function):
                reached.add(call.target)
    return reached


class IncorrectStrictEquality(AbstractDetector):
    _reached: set[Function] | None = None

    ANALYSES = (DATA_DEPENDENCY,)
    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "incorrect-equality"
    HELP = "Dangerous strict equalities"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#dangerous-strict-equalities"
    )

    WIKI_TITLE = "Dangerous strict equalities"
    WIKI_DESCRIPTION = "Use of strict equalities that can be easily manipulated by an attacker."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Crowdsale{
    function fund_reached() public returns(bool){
        return this.balance == 100 ether;
    }
```
`Crowdsale` relies on `fund_reached` to know when to stop the sale of tokens.
`Crowdsale` reaches 100 Ether. Bob sends 0.1 Ether. As a result, `fund_reached` is always false and the `crowdsale` never ends."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        """Don't use strict equality to determine if an account has enough Ether or tokens."""
    )

    sources_taint = [
        SolidityVariable("now"),
        SolidityVariableComposed("block.number"),
        SolidityVariableComposed("block.timestamp"),
    ]

    @staticmethod
    def is_direct_comparison(ir: Operation) -> TypeGuard[Binary]:
        return isinstance(ir, Binary) and ir.type == BinaryType.EQUAL

    @staticmethod
    def is_not_comparing_addresses(ir: Binary) -> bool:
        """
        Comparing addresses strictly should not be flagged.
        """

        left_type = ir.variable_left.type
        right_type = ir.variable_right.type
        if (
            isinstance(left_type, Type)
            and isinstance(right_type, Type)
            and is_underlying_type_address(left_type)
            and is_underlying_type_address(right_type)
        ):
            return False

        return True

    @staticmethod
    def tainted_operands(
        variables: Sequence[SourceMapping | None],
        taints: list[Variable | SolidityVariable],
        function: Function,
    ) -> LocalDependency:
        """Whether an operand depends on a taint in function itself, and the call sites
        passing a tainted argument to a parameter an operand depends on."""
        direct = False
        call_sites: list[Node] = []
        for var in variables:
            # Only variables can have data dependencies
            if not isinstance(var, (Variable, SolidityVariable)):
                continue
            dependency = dependency_in_function(var, taints, function, through_external_calls=False)
            direct = direct or dependency.direct
            call_sites += dependency.call_sites
        return LocalDependency(direct, tuple(call_sites))

    def taint_balance_equalities(
        self, functions: list[Function]
    ) -> list[Variable | SolidityVariable]:
        taints: list[Variable | SolidityVariable] = []
        for func in functions:
            for node in func.nodes:
                for ir in node.irs_ssa:
                    if ir.lvalue is None:
                        continue
                    if _reads_balance(ir) or (
                        isinstance(ir, Assignment) and ir.rvalue in self.sources_taint
                    ):
                        taints.append(ir.lvalue)
        return taints

    # Retrieve all tainted (node, function) pairs
    def tainted_equality_nodes(
        self,
        funcs: list[Function],
        taints: list[Variable | SolidityVariable],
    ) -> dict[FunctionContract, list[Comparison]]:
        """The tainted comparisons of each function, with the call sites passing the tainted
        arguments when the function does not read a taint itself."""
        results: dict[FunctionContract, list[Comparison]] = {}
        taints += self.sources_taint

        # The callers changing state may be in other contracts (a library's view function
        # called by a pool): reachability is over the whole compilation unit
        if self._reached is None:
            self._reached = _reached_by_state_changes(list(self.compilation_unit.functions))
        reached = self._reached
        for func in funcs:
            # Disable the detector on top level function until we have good taint on those
            # (functions are either top level functions or FunctionContract)
            if not isinstance(func, FunctionContract):
                continue
            # A comparison only an external call of a view function makes decides no state
            # change (crytic/slither#3041)
            if (func.view or func.pure) and func not in reached:
                continue
            for node in func.nodes:
                for ir in node.irs_ssa:
                    # Filter to only tainted equality (==) comparisons
                    if not (
                        self.is_direct_comparison(ir)
                        # Filter out address comparisons which may occur due to lack of field sensitivity in data dependency
                        and self.is_not_comparing_addresses(ir)
                        and not _is_unset_check(func, ir)
                    ):
                        continue
                    tainted = self.tainted_operands(ir.used, taints, func)
                    found = results.setdefault(func, [])
                    if tainted.direct:
                        found.append((node, ()))
                    # A pure function's comparisons guard arithmetic on its inputs
                    elif (
                        tainted.call_sites
                        and not func.pure
                        and all(n is not node for n, _ in found)
                    ):
                        found.append((node, tainted.call_sites))
                    if not found:
                        del results[func]

        return results

    def detect_strict_equality(
        self, contract: Contract
    ) -> tuple[dict[FunctionContract, list[Comparison]], list[Variable | SolidityVariable]]:
        """The tainted comparisons of contract's functions, and the taints (the balance
        reads and the block values)."""
        funcs: list[Function] = [*contract.all_functions_called, *contract.modifiers]

        # Taint all BALANCE accesses
        taints = self.taint_balance_equalities(funcs)

        # Accumulate tainted (node,function) pairs involved in strict equality (==) comparisons
        results = self.tainted_equality_nodes(funcs, taints)

        return results, taints

    def _flow(
        self,
        node: Node,
        function: Function,
        taints: list[Variable | SolidityVariable],
        sites: tuple[Node, ...],
    ) -> Flow | None:
        """How an operand of node's strict equality came to depend on a taint, under the
        rules of the decision."""
        rules = FlowRules(through_external_calls=False)
        for ir in node.irs_ssa:
            if not self.is_direct_comparison(ir):
                continue
            for operand in ir.used:
                if isinstance(operand, (Variable, SolidityVariable)):
                    flow = explain(operand, taints, function, rules, sites, node)
                    if flow is not None:
                        return flow
        return None

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        ret, taints = self.detect_strict_equality(contract)

        # sort ret to get deterministic results
        for f, nodes in sorted(ret.items(), key=lambda x: x[0].name):
            func_info: DETECTOR_INFO = [f, " uses a dangerous strict equality:\n"]

            # sort the nodes to get deterministic results
            nodes.sort(key=lambda x: x[0].node_id)

            # Output each node with the function info header as a separate result.
            for node, sites in nodes:
                node_info = func_info + ["\t- ", node, "\n"]
                # Call sites of several functions: sorted by source location
                for site in sorted(set(sites), key=lambda x: (str(x.source_mapping), x.node_id)):
                    node_info += ["\t\t- tainted argument passed at ", site, "\n"]
                flows: list[JsonDict] = []
                add_flow(node_info, flows, self._flow(node, f, taints, sites), node)

                res = self.generate_result(node_info, {"flow": flows} if flows else None)
                results.append(res)
        return results
