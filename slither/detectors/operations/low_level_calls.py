"""
Module detecting usage of low level calls
"""

from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.utils.output import Output


class LowLevelCalls(AbstractDetector):
    """
    Detect usage of low level calls
    """

    SCOPE = Scope.FUNCTION_DECLARATIONS
    ARGUMENT = "low-level-calls"
    HELP = "Low level calls"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#low-level-calls"

    WIKI_TITLE = "Low-level calls"
    WIKI_DESCRIPTION = "The use of low-level calls is error-prone. Low-level calls do not check for [code existence](https://solidity.readthedocs.io/en/v0.4.25/control-structures.html#error-handling-assert-require-revert-and-exceptions) or call success."
    WIKI_RECOMMENDATION = "Avoid low-level calls. Check the call success. If the call is meant for a contract, check for code existence."

    def visit_function(self, function: Function) -> list[Output]:
        """Detect the functions that use low level calls"""
        nodes: list[Node] = [ir.node for ir in function.low_level_calls]
        if not nodes:
            return []
        info: DETECTOR_INFO = ["Low level call in ", function, ":\n"]

        # sort the nodes to get deterministic results
        nodes.sort(key=lambda x: x.node_id)

        for node in nodes:
            info += ["\t- ", node, "\n"]

        return [self.generate_result(info)]
