"""
Module detecting unused return values from external calls
"""

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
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
from slither.slithir.variables import TupleVariable
from slither.utils.output import Output


def _reported_node(node: Node) -> Node:
    # The returns(...) variables of a try are defined in its success clause: report the try
    if node.type is NodeType.CATCH_NORMAL and node.fathers:
        return node.fathers[0]
    return node


class UnusedReturnValues(AbstractDetector):
    """
    If the return value of a function is never used, it's likely to be bug
    """

    ARGUMENT = "unused-return"
    HELP = "Unused return values"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#unused-return"

    WIKI_TITLE = "Unused return"
    WIKI_DESCRIPTION = (
        "The return value of an external call is not stored in a local or state variable."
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
                    isinstance(ir.function, Function)
                    and ir.function.solidity_signature
                    not in ["transfer(address,uint256)", "transferFrom(address,address,uint256)"]
                )
                or not isinstance(ir.function, Function)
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
        values_returned: list[tuple[Variable, int | None]] = []
        nodes_origin: dict[Variable, Operation] = {}

        for n in f.nodes:
            for ir in n.irs:
                # The operations matched by _is_instance all have an lvalue
                if self._is_instance(ir) and isinstance(ir, OperationWithLValue):
                    lvalue = ir.lvalue
                    # if a return value is stored in a state variable, it's ok
                    if lvalue and not isinstance(lvalue, StateVariable):
                        values_returned.append((lvalue, None))
                        nodes_origin[lvalue] = ir
                        if isinstance(lvalue, TupleVariable) and isinstance(lvalue.type, list):
                            # we iterate the number of elements the tuple has
                            # and add a (variable, index) in values_returned for each of them
                            for index in range(len(lvalue.type)):
                                values_returned.append((lvalue, index))
                for read in ir.read:
                    # Only variables can be in values_returned
                    if not isinstance(read, Variable):
                        continue
                    remove = (read, ir.index) if isinstance(ir, Unpack) else (read, None)
                    if remove in values_returned:
                        # this is needed to remove the tuple variable when the first time one of its element is used
                        if remove[1] is not None and (remove[0], None) in values_returned:
                            values_returned.remove((remove[0], None))
                        values_returned.remove(remove)
                        # When a tuple is used as a whole (e.g., return A()), remove all
                        # individual tuple element entries to avoid false positives
                        if (
                            remove[1] is None
                            and isinstance(read, TupleVariable)
                            and isinstance(read.type, list)
                            and len(read.type) > 0
                        ):
                            for index in range(len(read.type)):
                                tuple_elem = (read, index)
                                if tuple_elem in values_returned:
                                    values_returned.remove(tuple_elem)
        return [_reported_node(nodes_origin[value].node) for (value, _) in values_returned]

    def _detect(self) -> list[Output]:
        """Detect high level calls which return a value that are never used"""
        results: list[Output] = []
        for c in self.compilation_unit.contracts_derived:
            for f in c.functions_and_modifiers:
                unused_return = self.detect_unused_return_values(f)
                if unused_return:
                    for node in unused_return:
                        info: DETECTOR_INFO = [f, " ignores return value by ", node, "\n"]

                        res = self.generate_result(info)

                        results.append(res)

        return results
