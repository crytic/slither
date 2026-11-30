"""
Module detecting dangerous use of block.timestamp

"""

from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.analyses.data_dependency.data_dependency import dependency_in_function
from slither.core.cfg.node import Node
from slither.core.declarations import Function, Contract, FunctionContract
from slither.core.declarations.solidity_variables import (
    SolidityVariableComposed,
    SolidityVariable,
)
from slither.core.variables import Variable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    Operation,
    OperationWithLValue,
    SolidityCall,
    TypeConversion,
)
from slither.slithir.variables import Constant, TemporaryVariable
from slither.utils.output import Output


_CHECKS = ("require(bool)", "require(bool,string)", "require(bool,error)", "assert(bool)")


# The bounds of the integer types: comparing with one checks that a value fits a type
_TYPE_BOUNDS = frozenset(
    bound
    for size in range(8, 257, 8)
    for bound in (2**size - 1, 2**size, 2 ** (size - 1) - 1, 2 ** (size - 1), -(2 ** (size - 1)))
)

Definitions = dict[object, list[Operation]]


def _definitions(function: Function) -> Definitions:
    definitions: Definitions = {}
    for node in function.nodes:
        for ir in node.irs:
            if isinstance(ir, OperationWithLValue) and ir.lvalue is not None:
                definitions.setdefault(ir.lvalue, []).append(ir)
    return definitions


def _origin(value: object, definitions: Definitions) -> object:
    """value before the copies and conversions that define it (when each has one definition)."""
    seen: set[int] = set()
    while id(value) not in seen:
        seen.add(id(value))
        defs = definitions.get(value, [])
        if len(defs) != 1:
            return value
        ir = defs[0]
        if isinstance(ir, Assignment):
            value = ir.rvalue
        elif isinstance(ir, TypeConversion):
            value = ir.variable
        else:
            return value
    return value


def _is_range_check(ir: Binary, definitions: Definitions) -> bool:
    """A comparison deciding whether a value fits a type, not what the value is: with an
    integer type's bound (SafeCast's `value > type(uint48).max`), or with the value's own
    conversion (`int64(value) != value`)."""
    left = _origin(ir.variable_left, definitions)
    right = _origin(ir.variable_right, definitions)
    for operand in (left, right):
        if isinstance(operand, Constant) and operand.value in _TYPE_BOUNDS:
            return True
    converted = ir.variable_left is not left or ir.variable_right is not right
    return converted and left is right


def _compared(node: Node, definitions: Definitions) -> list[object]:
    """The values a node decides on: the operands of its Boolean comparisons and the condition
    of its require or assert (not every variable the node reads, such as the mapping a
    compared field is read from). Range checks decide nothing about the time."""
    values: list[object] = []
    for ir in node.irs:
        if isinstance(ir, Binary) and BinaryType.return_bool(ir.type):
            if not _is_range_check(ir, definitions):
                values += ir.read
        elif isinstance(ir, SolidityCall) and ir.function.name in _CHECKS and ir.arguments:
            # A condition computed in the node is judged by its comparisons
            condition = ir.arguments[0]
            if not isinstance(condition, TemporaryVariable):
                values.append(condition)
    return values


_TIMESTAMP = (SolidityVariableComposed("block.timestamp"), SolidityVariable("now"))


def _location(node: Node) -> tuple[str, int]:
    """Sort key of nodes from several functions: their source location, then their id."""
    return str(node.source_mapping), node.node_id


class _Uses:
    """Timestamp-dependent comparisons by function, each with the call sites passing the
    timestamp-dependent arguments it compares when it does not read the timestamp itself.
    The copies of an inherited function share one entry, and a node is kept once per source
    location (a copy may see the timestamp where the declared function does not, through an
    override such as `clock()`)."""

    def __init__(self) -> None:
        self.functions: dict[str, Function] = {}
        self.comparisons: dict[str, dict[str, tuple[Node, dict[str, Node]]]] = {}

    def add(self, function: Function, node: Node, call_sites: tuple[Node, ...]) -> None:
        key = function.canonical_name
        self.functions.setdefault(key, function)
        nodes = self.comparisons.setdefault(key, {})
        _, sites = nodes.setdefault(str(node.source_mapping), (node, {}))
        for site in call_sites:
            sites.setdefault(str(site.source_mapping), site)


def _timestamp_uses(contract: Contract, uses: _Uses) -> None:
    """Collect the comparisons of contract's functions that depend on the timestamp, by
    themselves or through the arguments of some call sites (callers' arguments are not merged
    into the parameters)."""
    for function in contract.functions:
        declared = function.contract_declarer == contract
        definitions = _definitions(function)
        for node in function.nodes:
            for value in _compared(node, definitions):
                if not isinstance(value, (Variable, SolidityVariable)):
                    continue
                dependency = dependency_in_function(
                    value, _TIMESTAMP, function, through_external_calls=False
                )
                if dependency.direct and declared:
                    uses.add(function, node, ())
                elif dependency.call_sites and not function.pure:
                    # A pure function's comparisons guard arithmetic on its inputs: what
                    # its callers decide with the result is reported in the callers
                    uses.add(function, node, dependency.call_sites)


class Timestamp(AbstractDetector):
    ANALYSES = (DATA_DEPENDENCY,)
    ARGUMENT = "timestamp"
    HELP = "Dangerous usage of `block.timestamp`"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#block-timestamp"

    WIKI_TITLE = "Block timestamp"
    WIKI_DESCRIPTION = (
        "Dangerous usage of `block.timestamp`. `block.timestamp` can be manipulated by miners. "
        "A comparison of a parameter is reported in its function, with the call sites passing "
        "a timestamp-dependent argument, unless the function is pure (an arithmetic helper). "
        "Range checks (a value compared with an integer type's "
        "bound or with its own conversion, as SafeCast does) are not reported."
    )
    WIKI_EXPLOIT_SCENARIO = """"Bob's contract relies on `block.timestamp` for its randomness. Eve is a miner and manipulates `block.timestamp` to exploit Bob's contract."""
    WIKI_RECOMMENDATION = "Avoid relying on `block.timestamp`."

    def _detect(self) -> list[Output]:
        """"""
        results = []
        uses = _Uses()
        for c in self.contracts:
            _timestamp_uses(c, uses)

        for key, func in uses.functions.items():
            info: DETECTOR_INFO = [func, " uses timestamp for comparisons\n"]
            info += ["\tDangerous comparisons:\n"]
            # sort the nodes to get deterministic results
            comparisons = sorted(uses.comparisons[key].values(), key=lambda x: x[0].node_id)
            for node, sites in comparisons:
                info += ["\t- ", node, "\n"]
                for site in sorted(sites.values(), key=_location):
                    info += ["\t\t- timestamp-dependent argument passed at ", site, "\n"]
            results.append(self.generate_result(info))

        return results
