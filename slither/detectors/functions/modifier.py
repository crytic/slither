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


# The Yul builtins ending the call: they neither return the default value nor run `_`
_YUL_ENDS = (
    "revert(uint256,uint256)",
    "return(uint256,uint256)",
    "stop()",
    "invalid()",
)


def is_revert(node: Node) -> bool:
    return node.type is NodeType.THROW or any(
        ir.function is not None
        and (
            ir.function.name == "revert()"
            or ir.function.name == "revert(string)"
            or ir.function.name.startswith("revert ")  # SolidityCustomRevert
            or (node.is_yul and ir.function.name in _YUL_ENDS)
        )
        for ir in node.solidity_calls
    )


def _outer_scope_executes_or_reverts(modifier: Function) -> bool:
    """True if every path of modifier executes _; or reverts: no node ending the modifier is
    reachable from its entry without passing a placeholder or a revert"""
    entry = modifier.entry_point
    if entry is None:
        return False
    seen = {entry}
    worklist = [entry]
    while worklist:
        node = worklist.pop()
        if node.type is NodeType.PLACEHOLDER or is_revert(node):
            continue
        if not node.sons:
            return False
        for son in node.sons:
            if son not in seen:
                seen.add(son)
                worklist.append(son)
    return True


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
