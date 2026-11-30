"""
Module detecting missing zero address validation

An address that a caller controls reaches a sink where the zero address does harm: it is
stored in an address (or contract) state variable, it receives ether, or it is the
target of a low-level call (which succeeds on an account without code). The value-set
analysis decides whether the value is proven non-zero at the sink; the proof may come
from a require, an if-revert, an early return, a modifier, a helper function, or a
comparison with a constant equal to zero.
"""

from collections import defaultdict

from slither.analyses.dataflow.value_analysis import VALUE_ANALYSIS
from slither.analyses.data_dependency.data_dependency import (
    DATA_DEPENDENCY,
    get_dependencies_ssa,
    is_tainted,
    taint_sources,
)
from slither.analyses.dataflow.explain import Flow, FlowRules, chain, explain
from slither.analyses.dataflow.value_analysis import ValueDriver, value_analysis
from slither.analyses.dataflow.values import AbstractValue, Nullness
from slither.core.cfg.node import Node
from slither.core.declarations import Function
from slither.core.solidity_types import ElementaryType, ContractType
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.variable import Variable
from slither.detectors.abstract_detector import (
    DETECTOR_INFO,
    AbstractDetector,
    DetectorClassification,
)
from slither.slithir.operations import (
    Assignment,
    HighLevelCall,
    InternalCall,
    LibraryCall,
    LowLevelCall,
    Send,
    Transfer,
)
from slither.slithir.operations.operation import Operation
from slither.slithir.variables import Constant, StateIRVariable
from slither.utils.output import Output, flow_description, flow_element


def _address_like(type_: object) -> bool:
    if isinstance(type_, ElementaryType):
        return type_.name == "address"
    return isinstance(type_, ContractType)


def _proven_nonzero(value: AbstractValue | None) -> bool:
    """None means the point is unreachable, where nothing needs a check."""
    return value is None or value.nullness is Nullness.NONZERO


Sink = tuple[Node, Variable, tuple[Node, ...]]


class _Sinks:
    """Values that reach a sink without a proof that they are non-zero.

    An internal call is a sink for the arguments whose parameters reach a sink of the
    callee unchecked, so a check in the caller or in the callee both count; such a sink
    carries the callee's sink nodes. A call to a function reported on its own (a public or
    external function, a base constructor) is not a sink: it is reported once, there.
    """

    def __init__(self, driver: ValueDriver) -> None:
        self._driver = driver
        self._parameters: dict[Function, dict[int, tuple[Node, ...]]] = {}

    def unchecked(self, function: Function) -> list[Sink]:
        """(node, value, sink nodes of the callee, if the node calls a helper) of each sink
        of `function` whose value is not proven non-zero."""
        found: list[Sink] = []
        for node in function.nodes:
            for ir in node.irs_ssa:
                for value, proof, inner in self._values(node, ir):
                    if isinstance(value, Constant) or not isinstance(value, Variable):
                        continue
                    if _proven_nonzero(proof):
                        continue
                    # a check after the sink on every path to a normal exit reverts the sink
                    if _proven_nonzero(self._driver.value_at_exit(function, value)):
                        continue
                    found.append((node, value, inner))
        return found

    def _values(
        self, node: Node, ir: Operation
    ) -> list[tuple[object, AbstractValue | None, tuple[Node, ...]]]:
        driver = self._driver
        if isinstance(ir, Assignment) and isinstance(ir.lvalue, StateIRVariable):
            if not _address_like(ir.lvalue.type):
                return []
            return [(ir.lvalue, driver.value_after(node, ir, ir.lvalue), ())]
        if isinstance(ir, (Send, Transfer, LowLevelCall)):
            return [(ir.destination, driver.value_before(node, ir, ir.destination), ())]
        if isinstance(ir, InternalCall) and isinstance(ir.function, Function):
            if _reported_on_its_own(ir.function):
                return []
            arguments = ir.arguments
            return [
                (arguments[index], driver.value_before(node, ir, arguments[index]), inner)
                for index, inner in sorted(self.parameters(ir.function).items())
                if index < len(arguments)
            ]
        return []

    def parameters(self, function: Function) -> dict[int, tuple[Node, ...]]:
        """For each parameter of `function` that reaches one of its sinks unchecked, the
        nodes of those sinks (inside the helpers it calls, for a sink that is a call)."""
        known = self._parameters.get(function)
        if known is not None:
            return known
        self._parameters[function] = {}
        sinks: dict[int, tuple[Node, ...]] = {}
        for node, value, inner in self.unchecked(function):
            bases = _bases(function, value)
            for index, parameter in enumerate(function.parameters):
                if parameter in bases:
                    reached = sinks.get(index, ())
                    sinks[index] = reached + tuple(n for n in inner or (node,) if n not in reached)
        self._parameters[function] = sinks
        return sinks


def _reported_on_its_own(function: Function) -> bool:
    if function.is_constructor:
        # a base constructor is analyzed as an entry point of its own
        return True
    return function.visibility in ("public", "external") and not function.is_shadowed


def _bases(function: Function, value: Variable) -> set[object]:
    """Non-SSA variables `value` is computed from (itself included).

    Data dependency follows copies, conversions and merges, but not mapping or array
    keys: `owner = registry[addr]` does not depend on `addr`.
    """
    sources: set[object] = {value, *get_dependencies_ssa(value, function)}
    bases = {_base(source) for source in sources}
    return bases - _only_called(function, sources, _base(value))


def _base(variable: object) -> object:
    return getattr(variable, "non_ssa_version", None) or variable


def _only_called(function: Function, sources: set[object], sink: object) -> set[object]:
    """Variables that feed `sources` only as the target of a high-level call, directly or
    through copies, as `provider` in `p = provider; pool = p.getPool()`: a call on the zero
    address reverts, and the stored value is the call's result, not the variable."""
    reads: dict[object, list[tuple[object, bool]]] = {}
    for node in function.nodes:
        for ir in node.irs_ssa:
            if ir.lvalue not in sources:
                continue
            target = ir.destination if isinstance(ir, HighLevelCall) else None
            if isinstance(ir, LibraryCall):
                target = None
            for read in ir.read:
                reads.setdefault(_base(read), []).append((_base(ir.lvalue), read is target))
    # the greatest set closed under: every read is a call target or a copy into the set
    called = set(reads) - {sink}
    changed = True
    while changed:
        changed = False
        for variable in list(called):
            if any(not is_target and into not in called for into, is_target in reads[variable]):
                called.discard(variable)
                changed = True
    return called


def _reported_variables(function: Function, value: Variable) -> list[LocalVariable]:
    """The address parameters the sink value comes from; else the caller-controlled
    address locals it comes from (an address decoded from calldata, for example)."""
    bases = _bases(function, value)
    parameters = [p for p in function.parameters if p in bases and _address_like(p.type)]
    if parameters:
        return parameters
    return [
        local
        for local in function.local_variables
        if local in bases
        and _address_like(local.type)
        and is_tainted(local, function, ignore_generic_taint=True)
    ]


def _attribution_flow(
    function: Function, var: LocalVariable, value: Variable, node: Node
) -> Flow | None:
    """How value, used at node, comes from var in the function's own table (storage reads
    depend on the variable read); for a local, prefixed with how var came to depend on
    caller input, as _reported_variables decided."""
    rules = FlowRules(resolve_storage=False)
    attribution = explain(value, [var], function, rules, at=node)
    if attribution is None or var in function.parameters:
        return attribution
    sources = taint_sources(function.compilation_unit, ignore_generic_taint=True)
    taint_rules = FlowRules(expand_parameters=True, resolve_storage=False)
    taint = explain(var, sources, function, taint_rules)
    return attribution if taint is None else chain(taint, attribution)


class MissingZeroAddressValidation(AbstractDetector):
    """
    Missing zero address validation
    """

    ANALYSES = (DATA_DEPENDENCY, VALUE_ANALYSIS)

    ARGUMENT = "missing-zero-check"
    HELP = "Missing Zero Address Validation"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#missing-zero-address-validation"
    WIKI_TITLE = "Missing zero address validation"
    WIKI_DESCRIPTION = (
        "Detect an address parameter of a public or external function or of a constructor "
        "(base constructors included), or an address computed from one, that is stored in an address or contract state variable, "
        "receives ether, or is the target of a low-level call, directly or through an "
        "internal function, without being proven non-zero on every path. A check counts if "
        "it is a `require`/`assert`, an `if` that reverts or returns, a modifier, or a "
        "helper function, and if it compares the address with zero (a literal or a "
        "constant) or requires code at the address (`code.length`, `extcodesize`, or a "
        "high-level call, which reverts on an account without code). A check after the "
        "sink counts when it is on every path to a normal exit, since its revert undoes "
        "the sink. A comparison with any other address, such as `msg.sender == owner`, "
        "does not count. High-level calls are not sinks."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract C {

  modifier onlyAdmin {
    if (msg.sender != owner) throw;
    _;
  }

  function updateOwner(address newOwner) onlyAdmin external {
    owner = newOwner;
  }
}
```
Bob calls `updateOwner` without specifying the `newOwner`, so Bob loses ownership of the contract.
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Check that the address is not zero."

    def _detect(self) -> list[Output]:
        sinks = _Sinks(value_analysis(self.compilation_unit))
        results = []
        for function in self._entry_points():
            var_sinks: defaultdict[LocalVariable, dict[Node, tuple[Node, ...]]] = defaultdict(dict)
            sink_values: dict[tuple[LocalVariable, Node], Variable] = {}
            for node, value, inner in sinks.unchecked(function):
                for var in _reported_variables(function, value):
                    reached = var_sinks[var].get(node, ())
                    var_sinks[var][node] = reached + tuple(n for n in inner if n not in reached)
                    sink_values.setdefault((var, node), value)
            for var, nodes in var_sinks.items():
                info: DETECTOR_INFO = [var, " lacks a zero-check on ", ":\n"]
                flows = []
                for node, inner in nodes.items():
                    info += ["\t\t- ", node, "\n"]
                    for sink in inner:
                        info += ["\t\t\t- ", sink, "\n"]
                    flow = _attribution_flow(function, var, sink_values[(var, node)], node)
                    if flow is not None:
                        info += [flow_description(flow, "\t\t\t")]
                        flows.append(flow_element(flow, node))
                results.append(self.generate_result(info, {"flow": flows} if flows else None))
        return results

    def _entry_points(self) -> list[Function]:
        """Public and external functions of the most derived contracts, and each constructor
        of their inheritance chains once (crytic/slither#981): the deployer chooses the
        arguments of a base constructor too."""
        functions: list[Function] = []
        constructors: set[str] = set()
        for contract in self.compilation_unit.contracts_derived:
            functions += contract.functions_entry_points
            for constructor in contract.constructors:
                if constructor.canonical_name in constructors:
                    continue
                constructors.add(constructor.canonical_name)
                if constructor not in functions:
                    functions.append(constructor)
        return functions
