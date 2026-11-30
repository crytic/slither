"""
Module detecting modifiers that are not guaranteed to execute _; or revert()/throw

Note that require()/assert() are not considered here. Even if they
are in the outermost scope, they do not guarantee a revert, so a
default value can still be returned.
"""

from slither.core.declarations import Contract
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.utils.output import Output


def is_revert(node: Node) -> bool:
    return node.type == NodeType.THROW or any(
        ir.function is not None
        and (
            ir.function.name == "revert()"
            or ir.function.name == "revert(string)"
            or ir.function.name.startswith("revert ")  # SolidityCustomRevert
        )
        for ir in node.solidity_calls
    )


def _get_false_son(node: Node) -> Node | None:
    """Select the son node corresponding to a false branch
    Following this node stays on the outer scope of the function
    """
    if node.type == NodeType.IF:
        return node.sons[1]

    if node.type == NodeType.IFLOOP:
        return next(s for s in node.sons if s.type == NodeType.ENDLOOP)

    return None


def _outer_scope_executes_or_reverts(modifier: Function) -> bool:
    """True if a node in the outer scope of modifier executes _; or reverts"""
    node = modifier.entry_point
    node_seen: list[Node] = []
    while node is not None:
        node_seen.append(node)
        if node.type == NodeType.PLACEHOLDER or is_revert(node):
            return True
        # Move down, staying on the outer scope in branches
        if not node.sons:
            return False
        if node.contains_if():
            node = _get_false_son(node)
        elif node.sons[0] in node_seen:
            node = node.sons[1]
        else:
            node = node.sons[0]
    return False


class ModifierDefaultDetection(AbstractDetector):
    """
    Detector for modifiers that return a default value
    """

    SCOPE = Scope.CONTRACTS
    ARGUMENT = "incorrect-modifier"
    HELP = "Modifiers that can return the default value"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.HIGH
    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#incorrect-modifier"

    WIKI_TITLE = "Incorrect modifier"
    WIKI_DESCRIPTION = "If a modifier does not execute `_` or revert, the execution of the function will return the default value, which can be misleading for the caller."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
    modidfier myModif(){
        if(..){
           _;
        }
    }
    function get() myModif returns(uint){

    }
```
If the condition in `myModif` is false, the execution of `get()` will return 0."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "All the paths in a modifier must execute `_` or revert."

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        for mod in contract.modifiers:
            if mod.contract_declarer != contract or _outer_scope_executes_or_reverts(mod):
                continue
            info: DETECTOR_INFO = [
                "Modifier ",
                mod,
                " does not always execute _; or revert\n",
            ]
            results.append(self.generate_result(info))
        return results
