"""
Module detecting dangerous use of block.timestamp

"""

from slither.analyses.data_dependency.data_dependency import is_dependent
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


def _depends_on_timestamp(value: object, node: Node) -> bool:
    if not isinstance(value, (Variable, SolidityVariable)):
        return False
    return is_dependent(value, SolidityVariableComposed("block.timestamp"), node) or is_dependent(
        value, SolidityVariable("now"), node
    )


def _timestamp(func: Function) -> list[Node]:
    ret = {
        node
        for node in func.nodes
        if any(_depends_on_timestamp(value, node) for value in _compared(node))
    }
    return sorted(ret, key=lambda x: x.node_id)


def _detect_dangerous_timestamp(
    contract: Contract,
) -> list[tuple[FunctionContract, list[Node]]]:
    """
    Args:
        contract (Contract)
    Returns:
        list((Function), (list (Node)))
    """
    ret = []
    for f in [f for f in contract.functions if f.contract_declarer == contract]:
        nodes: list[Node] = _timestamp(f)
        if nodes:
            ret.append((f, nodes))
    return ret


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

        for c in self.contracts:
            dangerous_timestamp = _detect_dangerous_timestamp(c)
            for func, nodes in dangerous_timestamp:
                info: DETECTOR_INFO = [func, " uses timestamp for comparisons\n"]

                info += ["\tDangerous comparisons:\n"]

                # sort the nodes to get deterministic results
                nodes.sort(key=lambda x: x.node_id)

                for node in nodes:
                    info += ["\t- ", node, "\n"]

                res = self.generate_result(info)

                results.append(res)

        return results
