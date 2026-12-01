"""
Module detecting memory-safe-assembly annotations written in regular comments
"""

import re

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.detectors.scope import Scope
from slither.utils.output import Output

# Regular comments: `//` not followed by `/`, `/*` not followed by `*`
_REGULAR_COMMENT = re.compile(rb"(?<!/)//(?!/)[^\n]*|/\*(?!\*)[\s\S]*?\*/")
_ANNOTATION = b"@solidity memory-safe-assembly"


def _text_before(node: Node) -> bytes:
    """The source between the statement before node and node: its leading comments"""
    mapping = node.source_mapping
    if mapping is None:
        return b""
    source = node.compilation_unit.core.source_code.get(mapping.filename.absolute)
    if source is None:
        return b""
    prefix = source.encode("utf8")[: mapping.start]
    end_of_previous = max(prefix.rfind(b";"), prefix.rfind(b"{"), prefix.rfind(b"}"))
    return prefix[end_of_previous + 1 :]


def _ignored_annotations(function: Function) -> list[Node]:
    """The assembly blocks of function annotated memory-safe in a regular comment, which solc
    ignores (only NatSpec comments, `///` or `/** */`, carry the annotation)"""
    return [
        node
        for node in function.nodes
        if node.type is NodeType.ASSEMBLY
        and any(_ANNOTATION in c for c in _REGULAR_COMMENT.findall(_text_before(node)))
    ]


class MemorySafeComment(AbstractDetector):
    """
    memory-safe-assembly annotation in a regular comment
    """

    SCOPE = Scope.FUNCTION_DECLARATIONS
    LANGUAGE = "solidity"
    ARGUMENT = "memory-safe-comment"
    HELP = "memory-safe-assembly annotation in a regular comment"
    IMPACT = DetectorClassification.OPTIMIZATION
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#memory-safe-comment"

    WIKI_TITLE = "memory-safe-assembly annotation in a regular comment"
    WIKI_DESCRIPTION = (
        "Detects an assembly block annotated `@solidity memory-safe-assembly` in a regular comment "
        "(`//` or `/* */`, crytic/slither#2780). solc reads the annotation only in a NatSpec "
        "comment (`///` or `/** */`), so the block is not treated as memory-safe: the optimizer "
        "skips it, and via-IR compilation can fail with stack too deep."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
function freePointer() pure returns (uint256 p) {
    // @solidity memory-safe-assembly
    assembly {
        p := mload(0x40)
    }
}
```
The annotation is in a regular comment: solc ignores it and treats the block as not memory-safe."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        'Use `assembly ("memory-safe") { ... }` (solc >= 0.8.13), or write the annotation in a '
        "NatSpec comment: `/// @solidity memory-safe-assembly`."
    )

    def visit_function(self, function: Function) -> list[Output]:
        results: list[Output] = []
        for node in _ignored_annotations(function):
            info: DETECTOR_INFO = [
                function,
                " annotates an assembly block memory-safe in a regular comment, which solc "
                "ignores:\n\t- ",
                node,
                "\n",
            ]
            results.append(self.generate_result(info))
        return results
