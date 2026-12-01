"""
Module detecting usage of `tx.origin` in a conditional node
"""

from slither.core.cfg.node import Node
from slither.core.declarations import Function, SolidityVariableComposed
from slither.core.declarations.contract import Contract
from slither.core.declarations.function_contract import FunctionContract
from slither.core.variables.variable import Variable
from slither.slithir.operations import Assignment, Binary, BinaryType, TypeConversion
from slither.slithir.operations.operation import Operation
from slither.slithir.utils.ssa_form import BlockParameter
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output


_TX_ORIGIN = SolidityVariableComposed("tx.origin")
_MSG_SENDER = SolidityVariableComposed("msg.sender")


def _copy_of(function: Function, value: object, source: object, seen: set[object]) -> bool:
    """Whether the SSA value is source, or a copy or conversion of it, in function"""
    if value == source:
        return True
    if not isinstance(value, Variable) or value in seen:
        return False
    seen.add(value)
    step = function.ssa_definition(value)
    if isinstance(step, Assignment):
        return _copy_of(function, step.rvalue, source, seen)
    if isinstance(step, TypeConversion):
        return _copy_of(function, step.variable, source, seen)
    if isinstance(step, BlockParameter) and not step.is_entry:
        return any(_copy_of(function, incoming, source, seen) for incoming in step.read)
    return False


def _compared_with_sender(function: Function, ir: Operation, value: object) -> bool:
    """Whether ir compares value with msg.sender (or a copy of it)"""
    if not isinstance(ir, Binary) or ir.type not in (BinaryType.EQUAL, BinaryType.NOT_EQUAL):
        return False
    other = ir.variable_right if ir.variable_left is value else ir.variable_left
    return _copy_of(function, other, _MSG_SENDER, set())


class TxOrigin(AbstractDetector):
    """
    Detect usage of tx.origin in a conditional node
    """

    SCOPE = Scope.CONTRACTS
    ARGUMENT = "tx-origin"
    HELP = "Dangerous usage of `tx.origin`"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#dangerous-usage-of-txorigin"
    )

    WIKI_TITLE = "Dangerous usage of `tx.origin`"
    WIKI_DESCRIPTION = "`tx.origin`-based protection can be abused by a malicious contract if a legitimate user interacts with the malicious contract."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract TxOrigin {
    address owner = msg.sender;

    function bug() {
        require(tx.origin == owner);
    }
```
Bob is the owner of `TxOrigin`. Bob calls Eve's contract. Eve's contract calls `TxOrigin` and bypasses the `tx.origin` protection."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Do not use `tx.origin` for authorization."

    @staticmethod
    def _contains_incorrect_tx_origin_use(node: Node) -> bool:
        """
        Check if the node uses tx.origin, or a copy of it, other than to compare it with
        msg.sender: `msg.sender == tx.origin` tells an externally owned account apart.
        """
        function = node.function
        for ir in node.irs_ssa:
            for value in ir.read:
                if not _copy_of(function, value, _TX_ORIGIN, set()):
                    continue
                if not _compared_with_sender(function, ir, value):
                    return True
        return False

    def detect_tx_origin(self, contract: Contract) -> list[tuple[FunctionContract, list[Node]]]:
        ret = []
        for f in contract.functions:
            nodes = f.nodes
            condtional_nodes = [
                n for n in nodes if n.contains_if() or n.contains_require_or_assert()
            ]
            bad_tx_nodes = [
                n for n in condtional_nodes if self._contains_incorrect_tx_origin_use(n)
            ]
            if bad_tx_nodes:
                ret.append((f, bad_tx_nodes))
        return ret

    def visit_contract(self, contract: Contract) -> list[Output]:
        """Detect the functions that use tx.origin in a conditional node"""
        results: list[Output] = []
        values = self.detect_tx_origin(contract)
        for func, nodes in values:
            for node in nodes:
                info: DETECTOR_INFO = [func, " uses tx.origin for authorization: ", node, "\n"]
                res = self.generate_result(info)
                results.append(res)
        return results
