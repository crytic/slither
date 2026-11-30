"""
Module detecting unused return values from external calls
"""

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.core.declarations import Contract
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import (
    HighLevelCall,
    Assignment,
    Unpack,
    Operation,
    OperationWithLValue,
)
from slither.utils.output import Output


def _reported_node(node: Node) -> Node:
    # The returns(...) variables of a try are defined in its success clause: report the try
    if node.type is NodeType.CATCH_NORMAL and node.fathers:
        return node.fathers[0]
    return node


def _record_returned(
    ir: OperationWithLValue,
    values_returned: list[Variable],
    nodes_origin: dict[Variable, Operation],
) -> None:
    """Track the value returned by ir"""
    lvalue = ir.lvalue
    # if a return value is stored in a state variable, it's ok
    if not lvalue or isinstance(lvalue, StateVariable):
        return
    values_returned.append(lvalue)
    nodes_origin[lvalue] = ir


class UnusedReturnValues(AbstractDetector):
    """
    If the return value of a function is never used, it's likely to be bug
    """

    SCOPE = Scope.REACHABLE_FUNCTIONS
    ARGUMENT = "unused-return"
    HELP = "Unused return values"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#unused-return"

    WIKI_TITLE = "Unused return"
    WIKI_DESCRIPTION = (
        "The return value of an external call is not stored in a local or state variable. "
        "Elements left out of a destructuring assignment (`(a, ) = c.f()`) are discarded on "
        "purpose and not reported."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract MyConc{
    using SafeMath for uint;
    function my_func(uint a, uint b) public{
        a.add(b);
    }
}
```
`MyConc` calls `add` of `SafeMath`, but does not store the result in `a`. As a result, the computation has no effect."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Ensure that all the return values of the function calls are used."

    def _is_instance(self, ir: Operation) -> bool:
        return (
            isinstance(ir, HighLevelCall)
            and (
                (
                    ir.called_function is not None
                    and ir.called_function.solidity_signature
                    not in ["transfer(address,uint256)", "transferFrom(address,address,uint256)"]
                )
                or ir.called_function is None
            )
        ) or (ir.node.type is NodeType.CATCH_NORMAL and isinstance(ir, (Assignment, Unpack)))

    def detect_unused_return_values(self, f: Function) -> list[Node]:
        """
            Return the nodes where the return value of a call is unused
        Args:
            f (Function)
        Returns:
            list(Node)
        """
        values_returned: list[Variable] = []
        nodes_origin: dict[Variable, Operation] = {}

        for n in f.nodes:
            for ir in n.irs:
                # The operations matched by _is_instance all have an lvalue
                if self._is_instance(ir) and isinstance(ir, OperationWithLValue):
                    _record_returned(ir, values_returned, nodes_origin)
                # Destructuring a returned tuple uses it: an element left out of the
                # pattern, as in `(a, ) = f()`, is an explicit discard
                for read in ir.read:
                    if isinstance(read, Variable) and read in values_returned:
                        values_returned.remove(read)
        return [_reported_node(nodes_origin[value].node) for value in values_returned]

    def visit_reachable_function(self, contract: Contract, function: Function) -> list[Output]:
        """Detect high level calls which return a value that are never used"""
        results: list[Output] = []
        unused_return = self.detect_unused_return_values(function)
        if unused_return:
            for node in unused_return:
                info: DETECTOR_INFO = [function, " ignores return value by ", node, "\n"]

                res = self.generate_result(info)

                results.append(res)
        return results
