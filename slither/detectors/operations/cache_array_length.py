from slither.analyses.storage_pointer import points_to
from slither.analyses.storage_pointer import STORAGE_POINTERS
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.core.declarations.binding import CallKind
from slither.core.expressions import BinaryOperation, Identifier, MemberAccess, UnaryOperation
from slither.core.solidity_types import ArrayType
from slither.core.variables import StateVariable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import Length, Delete, HighLevelCall, Operation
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
    in (what node.all_slithir_operations() lists)."""
    operations = [(binding, ir) for ir in node.irs]
    for call in binding.calls_at(node):
        callee = call.inline_callee if call.kind is CallKind.INTERNAL else None
        if callee is not None:
            operations += [(b, ir) for b, n in callee.all_bound_nodes() for ir in n.irs]
    return operations


def _may_reference_length(binding: Function, op: Operation, array: StateVariable) -> bool:
    if isinstance(op, Length) and _may_refer_to(binding, op.value, array):
        # op accesses array.length, not necessarily modifying it
        return True
    if isinstance(op, Delete):
        # take into account only delete entire array, since delete array[i] doesn't change `array.length`
        return (
            isinstance(op.expression, UnaryOperation)
            and isinstance(op.expression.expression, Identifier)
            and _may_refer_to(binding, op.expression.expression.value, array)
        )
    return (
        isinstance(op, HighLevelCall)
        and op.called_function is not None
        and not op.called_function.view
        and not op.called_function.pure
    )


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
    def _is_identifier_member_access_comparison(exp: BinaryOperation) -> bool:
        """
        Checks whether a BinaryOperation `exp` is an operation on Identifier and MemberAccess.
        """
        return (
            isinstance(exp.expression_left, Identifier)
            and isinstance(exp.expression_right, MemberAccess)
        ) or (
            isinstance(exp.expression_left, MemberAccess)
            and isinstance(exp.expression_right, Identifier)
        )

    @staticmethod
    def _extract_array_from_length_member_access(exp: MemberAccess) -> StateVariable | None:
        """
        Given a member access `exp`, it returns state array which `length` member is accessed through `exp`.
        If array is not a state array or its `length` member is not referenced, it returns `None`.
        """
        if exp.member_name != "length":
            return None
        if not isinstance(exp.expression, Identifier):
            return None
        if not isinstance(exp.expression.value, StateVariable):
            return None
        if not isinstance(exp.expression.value.type, ArrayType):
            return None
        return exp.expression.value

    @staticmethod
    def _is_loop_referencing_array_length(
        binding: Function, node: Node, visited: set[Node], array: StateVariable, depth: int
    ) -> bool:
        """
        For a given loop, checks if it references `array.length` at some point.
        Will also return True if `array.length` is referenced but not changed.
        This may potentially generate false negatives in the detector, but it was done this way because:
        - situations when array `length` is referenced but not modified in loop are rare
        - checking if `array.length` is indeed modified would require much more work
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
        if node.type == NodeType.EXPRESSION:
            operations = _bound_operations(binding, node)
            if any(_may_reference_length(b, op, array) for b, op in operations):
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
        Returns the state array whose `length` is compared in the loop condition `if_node`, if any.
        """
        if if_node.type != NodeType.IFLOOP:
            return None
        exp = if_node.expression
        if not isinstance(exp, BinaryOperation):
            return None
        if not CacheArrayLength._is_identifier_member_access_comparison(exp):
            return None
        if isinstance(exp.expression_right, MemberAccess):
            return CacheArrayLength._extract_array_from_length_member_access(exp.expression_right)
        if isinstance(exp.expression_left, MemberAccess):
            return CacheArrayLength._extract_array_from_length_member_access(exp.expression_left)
        return None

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
