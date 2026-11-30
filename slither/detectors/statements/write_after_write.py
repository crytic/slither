from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.core.solidity_types import ElementaryType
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
    OperationWithLValue,
    HighLevelCall,
    InternalDynamicCall,
    InternalCall,
    LowLevelCall,
    Operation,
)
from slither.slithir.variables import ReferenceVariable, TemporaryVariable, TupleVariable
from slither.slithir.variables.variable import SlithIRVariable
from slither.utils.output import Output


def _remove_states(written: dict[Variable, Node]) -> None:
    for key in list(written.keys()):
        if isinstance(key, StateVariable):
            del written[key]


def _forget_if_read(var: object, written: dict[Variable, Node]) -> None:
    if (
        isinstance(var, Variable)
        and isinstance(var.type, ElementaryType)
        and not isinstance(var, SlithIRVariable)
        and var in written
    ):
        del written[var]


def _handle_internal_call(function: Function, written: dict[Variable, Node]) -> None:
    if function.all_high_level_calls() or function.all_library_calls():
        _remove_states(written)

    for read in function.all_state_variables_read():
        _forget_if_read(read, written)


def _record_write(
    ir: OperationWithLValue,
    written: dict[Variable, Node],
    ret: list[tuple[Variable, Node, Node]],
) -> None:
    lvalue = ir.lvalue
    # Until we have a better handling of mapping/array we only look for simple types
    if not (
        lvalue
        and isinstance(lvalue.type, ElementaryType)
        and not isinstance(lvalue, (ReferenceVariable, TemporaryVariable, TupleVariable))
    ):
        return
    if lvalue.name == "_":
        return
    if lvalue in written:
        ret.append((lvalue, written[lvalue], ir.node))
    written[lvalue] = ir.node


def _handle_ir(
    ir: Operation,
    written: dict[Variable, Node],
    ret: list[tuple[Variable, Node, Node]],
) -> None:
    if isinstance(ir, (HighLevelCall, InternalDynamicCall, LowLevelCall)):
        _remove_states(written)

    if isinstance(ir, InternalCall):
        if not ir.function:
            return
        _handle_internal_call(ir.function, written)

    for read in ir.read:
        _forget_if_read(read, written)

    if isinstance(ir, OperationWithLValue):
        _record_write(ir, written, ret)


def _detect_write_after_write(
    node: Node,
    explored: set[Node],
    written: dict[Variable, Node],
    ret: list[tuple[Variable, Node, Node]],
) -> None:
    if node in explored:
        return

    explored.add(node)

    # We could report write after write for, but this lead to a lot of FP due to the initialization to zero pattern:
    # uint a = 0;
    # a = 10;
    # To do better, we could filter out if the variable is init to zero
    if node.type != NodeType.VARIABLE:
        for ir in node.irs:
            _handle_ir(ir, written, ret)

    if len(node.sons) > 1:
        written = {}
    for son in node.sons:
        _detect_write_after_write(son, explored, dict(written), ret)


class WriteAfterWrite(AbstractDetector):
    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "write-after-write"
    HELP = "Unused write"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#write-after-write"

    WIKI_TITLE = "Write after write"
    WIKI_DESCRIPTION = """Detects variables that are written but never read and written again."""

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
    ```solidity
    contract Buggy{
        function my_func() external initializer{
            // ...
            a = b;
            a = c;
            // ..
        }
    }
    ```
    `a` is first assigned to `b`, and then to `c`. As a result the first write does nothing."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = """Fix or remove the writes."""

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        for function in contract.functions:
            if function.entry_point:
                ret: list[tuple[Variable, Node, Node]] = []
                _detect_write_after_write(function.entry_point, set(), {}, ret)
                for var, node1, node2 in ret:
                    info: DETECTOR_INFO = [
                        var,
                        " is written in both\n\t",
                        node1,
                        "\n\t",
                        node2,
                        "\n",
                    ]

                    res = self.generate_result(info)
                    results.append(res)
        return results
