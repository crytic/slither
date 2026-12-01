"""
Module detecting usage of inline assembly
"""

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations.function import Function, FunctionLanguage
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output


class Assembly(AbstractDetector):
    """
    Detect usage of inline assembly
    """

    SCOPE = Scope.FUNCTION_DECLARATIONS
    ARGUMENT = "assembly"
    HELP = "Assembly usage"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#assembly-usage"

    WIKI_TITLE = "Assembly usage"
    WIKI_DESCRIPTION = (
        "The use of assembly is error-prone and should be avoided. Each function holding "
        "inline assembly is reported once; the Yul functions declared inside its blocks are "
        "part of that finding."
    )
    WIKI_RECOMMENDATION = "Do not use `evm` assembly."

    @staticmethod
    def _contains_inline_assembly_use(node: Node) -> bool:
        """
             Check if the node contains ASSEMBLY type
        Returns:
            (bool)
        """
        return node.type == NodeType.ASSEMBLY

    def visit_function(self, function: Function) -> list[Output]:
        """Detect the functions that use inline assembly"""
        # A function declared in an inline-assembly block is reported with the function
        # holding that block
        if function.function_language is FunctionLanguage.Yul:
            return []
        nodes = [n for n in function.nodes if self._contains_inline_assembly_use(n)]
        if not nodes:
            return []
        info: DETECTOR_INFO = [function, " uses assembly\n"]

        # sort the nodes to get deterministic results
        nodes.sort(key=lambda x: x.node_id)

        for node in nodes:
            info += ["\t- ", node, "\n"]

        return [self.generate_result(info)]
