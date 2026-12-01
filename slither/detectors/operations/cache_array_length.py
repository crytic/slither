from slither.analyses.storage_pointer import points_to
from slither.analyses.storage_pointer import STORAGE_POINTERS
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.core.declarations.binding import CallKind
from slither.core.variables.variable import Variable
from slither.core.solidity_types import ArrayType
from slither.core.variables import StateVariable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import Binary, Condition, Delete, HighLevelCall, Length, Operation
from slither.slithir.variables import Constant, ReferenceVariable, TemporaryVariable
from slither.utils.loops import loop_depth_change
from slither.utils.output import Output


def _may_refer_to(binding: Function, value: object, array: StateVariable) -> bool:
    """Whether value, read in binding, may be array itself or a storage reference to it
    (a local storage pointer, or a storage parameter bound to it by some caller)."""
    if value == array:
        return True
    return array in points_to(binding, value)


def _bound_operations(binding: Function, node: Node) -> list[tuple[Function, Operation]]:
    """The operations of node and of the internal calls it makes, with the binding each runs
    in (what binding.operations_at(node) lists)."""
    operations = [(binding, ir) for ir in node.irs]
    for call in binding.calls_at(node):
        callee = call.inline_callee if call.kind is CallKind.INTERNAL else None
        if callee is not None:
            operations += [(b, ir) for b, n in callee.all_bound_nodes() for ir in n.irs]
    return operations


def _may_modify_length(binding: Function, node: Node, array: StateVariable) -> bool:
    """Whether node (or a function it calls internally) may change the length of array: a
    write to its length (push and pop), a delete of the whole array, or an external call to a
    function that is not view or pure."""
    operations = _bound_operations(binding, node)
    lengths = {
        op.lvalue
        for b, op in operations
        if isinstance(op, Length) and _may_refer_to(b, op.value, array)
    }
    for b, op in operations:
        if not isinstance(op, Length) and op.lvalue is not None and op.lvalue in lengths:
            return True
        # take into account only delete entire array, since delete array[i] doesn't change `array.length`
        if isinstance(op, Delete):
            deleted = op.variable
            if (
                op.origin is None
                and not isinstance(deleted, (ReferenceVariable, TemporaryVariable))
                and _may_refer_to(b, deleted, array)
            ):
                return True
        if (
            isinstance(op, HighLevelCall)
            and op.called_function is not None
            and not op.called_function.view
            and not op.called_function.pure
        ):
            return True
    return False


def _length_array(node: Node, value: object) -> StateVariable | None:
    """The state array whose length node reads into value"""
    for ir in node.irs_of(Length):
        if ir.lvalue is value:
            array = ir.value
            if isinstance(array, StateVariable) and isinstance(array.type, ArrayType):
                return array
    return None


def _compared_array_length(node: Node) -> StateVariable | None:
    """The state array of `i < array.length` (or any comparison of a variable with the length),
    when it is the condition of node"""
    conditions = node.irs_of(Condition)
    if len(conditions) != 1:
        return None
    tested = conditions[0].value
    comparison = next((ir for ir in node.irs_of(Binary) if ir.lvalue is tested), None)
    if comparison is None:
        return None
    left, right = comparison.variable_left, comparison.variable_right
    for length, other in ((right, left), (left, right)):
        array = _length_array(node, length)
        named = not isinstance(other, (Constant, ReferenceVariable, TemporaryVariable))
        if array is not None and named and isinstance(other, Variable):
            return array
    return None


class CacheArrayLength(AbstractDetector):
    """
    Detects `for` loops that use `length` member of some storage array in their loop condition and don't modify it.
    """

    ANALYSES = (STORAGE_POINTERS,)

    ARGUMENT = "cache-array-length"
    HELP = (
        "Detects `for` loops that use `length` member of some storage array in their loop condition and don't "
        "modify it."
    )
    IMPACT = DetectorClassification.OPTIMIZATION
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#cache-array-length"

    WIKI_TITLE = "Cache array length"
    WIKI_DESCRIPTION = (
        "Detects `for` loops that use `length` member of some storage array in their loop condition "
        "and don't modify it. "
    )
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract C
{
    uint[] array;

    function f() public
    {
        for (uint i = 0; i < array.length; i++)
        {
            // code that does not modify length of `array`
        }
    }
}
```
Since the `for` loop in `f` doesn't modify `array.length`, it is more gas efficient to cache it in some local variable and use that variable instead, like in the following example:

```solidity
contract C
{
    uint[] array;

    function f() public
    {
        uint array_length = array.length;
        for (uint i = 0; i < array_length; i++)
        {
            // code that does not modify length of `array`
        }
    }
}
```
    """
    WIKI_RECOMMENDATION = (
        "Cache the lengths of storage arrays if they are used and not modified in `for` loops."
    )

    @staticmethod
    def _is_loop_referencing_array_length(
        binding: Function, node: Node, visited: set[Node], array: StateVariable, depth: int
    ) -> bool:
        """
        For a given loop, checks if it may change `array.length` at some point.
        """
        visited.add(node)
        depth += loop_depth_change(node)
        if depth == 0:
            return False

        # Array length may change in the following situations:
        # - when `push` is called
        # - when `pop` is called
        # - when `delete` is called on the entire array
        # - when external function call is made (instructions from internal function calls are already in
        #   `_bound_operations`, so we don't need to handle internal calls separately)
        if _may_modify_length(binding, node, array):
            return True

        for son in node.sons:
            if son not in visited:
                if CacheArrayLength._is_loop_referencing_array_length(
                    binding, son, visited, array, depth
                ):
                    return True
        return False

    @staticmethod
    def _array_in_loop_condition(if_node: Node) -> StateVariable | None:
        """
        Returns the state array whose `length` is compared in the loop condition `if_node`, if any:
        the condition compares a variable with `array.length`.
        """
        if if_node.type != NodeType.IFLOOP:
            return None
        return _compared_array_length(if_node)

    @staticmethod
    def _handle_loops(binding: Function, non_optimal_array_len_usages: list[Node]) -> None:
        """
        For each loop, checks if it has a comparison with `length` array member and, if it has, checks whether that
        array size could potentially change in that loop.
        If it cannot, the loop condition is added to `non_optimal_array_len_usages`.
        There may be some false negatives here - see docs for `_is_loop_referencing_array_length` for more information.
        """
        for node in binding.nodes:
            if node.type != NodeType.STARTLOOP:
                continue
            if_node = node.sons[0]
            array = CacheArrayLength._array_in_loop_condition(if_node)
            if array is None:
                continue

            visited: set[Node] = set()
            if not CacheArrayLength._is_loop_referencing_array_length(
                binding, if_node, visited, array, 1
            ):
                non_optimal_array_len_usages.append(if_node)

    @staticmethod
    def _get_non_optimal_array_len_usages_for_function(f: Function) -> list[Node]:
        """
        Finds non-optimal usages of array length in loop conditions in a given function.
        """
        non_optimal_array_len_usages: list[Node] = []
        CacheArrayLength._handle_loops(f, non_optimal_array_len_usages)

        return non_optimal_array_len_usages

    @staticmethod
    def _get_non_optimal_array_len_usages(functions: list[Function]) -> list[Node]:
        """
        Finds non-optimal usages of array length in loop conditions in given functions.
        """
        non_optimal_array_len_usages: list[Node] = []

        for f in functions:
            non_optimal_array_len_usages += (
                CacheArrayLength._get_non_optimal_array_len_usages_for_function(f)
            )

        return non_optimal_array_len_usages

    def _detect(self) -> list[Output]:
        results: list[Output] = []

        non_optimal_array_len_usages = CacheArrayLength._get_non_optimal_array_len_usages(
            self.compilation_unit.functions
        )
        for usage in non_optimal_array_len_usages:
            info: DETECTOR_INFO = [
                "Loop condition ",
                usage,
                " should use cached array length instead of referencing `length` member "
                "of the storage array.\n ",
            ]
            res = self.generate_result(info)
            results.append(res)
        return results
