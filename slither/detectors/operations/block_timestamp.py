"""
Module detecting dangerous use of block.timestamp

"""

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
from slither.slithir.operations import Binary, BinaryType, SolidityCall
from slither.slithir.variables import TemporaryVariable
from slither.utils.output import Output


_CHECKS = ("require(bool)", "require(bool,string)", "require(bool,error)", "assert(bool)")


def _compared(node: Node) -> list[object]:
    """The values a node decides on: the operands of its Boolean comparisons and the condition
    of its require or assert (not every variable the node reads, such as the mapping a
    compared field is read from)."""
    values: list[object] = []
    for ir in node.irs:
        if isinstance(ir, Binary) and BinaryType.return_bool(ir.type):
            values += ir.read
        elif isinstance(ir, SolidityCall) and ir.function.name in _CHECKS and ir.arguments:
            # A condition computed in the node is judged by its comparisons
            condition = ir.arguments[0]
            if not isinstance(condition, TemporaryVariable):
                values.append(condition)
    return values


_TIMESTAMP = (SolidityVariableComposed("block.timestamp"), SolidityVariable("now"))


class _Uses:
    """Timestamp-dependent comparisons and call sites, by function. The copies of an
    inherited function share one entry, and a call site is kept once per source location
    (a copy may see the timestamp where the declared function does not, through an override
    such as `clock()`)."""

    def __init__(self) -> None:
        self.functions: dict[str, Function] = {}
        self.comparisons: dict[str, set[Node]] = {}
        self.call_sites: dict[str, dict[str, Node]] = {}

    def _key(self, function: Function) -> str:
        key = function.canonical_name
        self.functions.setdefault(key, function)
        return key

    def add_comparison(self, function: Function, node: Node) -> None:
        self.comparisons.setdefault(self._key(function), set()).add(node)

    def add_call_site(self, node: Node) -> None:
        sites = self.call_sites.setdefault(self._key(node.function), {})
        sites.setdefault(str(node.source_mapping), node)


def _timestamp_uses(contract: Contract, uses: _Uses) -> None:
    """Collect the comparisons of contract's functions that depend on the timestamp by
    themselves, and the call sites passing a timestamp-dependent argument to a compared
    parameter (callers' arguments are not merged into the parameters)."""
    for function in contract.functions:
        declared = function.contract_declarer == contract
        for node in function.nodes:
            for value in _compared(node):
                if not isinstance(value, (Variable, SolidityVariable)):
                    continue
                dependency = dependency_in_function(value, _TIMESTAMP, function)
                if dependency.direct and declared:
                    uses.add_comparison(function, node)
                for site in dependency.call_sites:
                    uses.add_call_site(site)


class Timestamp(AbstractDetector):
    ARGUMENT = "timestamp"
    HELP = "Dangerous usage of `block.timestamp`"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#block-timestamp"

    WIKI_TITLE = "Block timestamp"
    WIKI_DESCRIPTION = (
        "Dangerous usage of `block.timestamp`. `block.timestamp` can be manipulated by miners."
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
            # sort the nodes to get deterministic results
            nodes = sorted(uses.comparisons.get(key, set()), key=lambda x: x.node_id)
            if nodes:
                info += ["\tDangerous comparisons:\n"]
                for node in nodes:
                    info += ["\t- ", node, "\n"]
            sites = sorted(uses.call_sites.get(key, {}).values(), key=lambda x: x.node_id)
            if sites:
                info += ["\tCalls passing a timestamp-dependent argument to a comparison:\n"]
                for node in sites:
                    info += ["\t- ", node, "\n"]
            results.append(self.generate_result(info))

        return results
