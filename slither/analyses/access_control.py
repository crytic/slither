"""Whether a function is restricted to privileged callers.

A function is caller-restricted when an arbitrary caller cannot complete it: every path
reverts on a condition comparing msg.sender (or a value returned from it, such as
`_msgSender()`) with an address read from storage. This reuses the symbolic evaluation
of the reentrancy analysis (slither.analyses.reentrancy.effects), run in the frame of a
caller that is not a privileged account stored in the contract; it follows internal
calls, their returns and modifiers.

That evaluation does not know the value of immutable and constant addresses, so a
condition comparing msg.sender directly with one is recognized separately.
"""

from slither.analyses.access_path import OTHER_CALLER
from slither.analyses.reentrancy.effects import EffectSummaries, Frame
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityVariableComposed
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations.binary import Binary, BinaryType

KEY_SUMMARIES = "ACCESS_CONTROL_SUMMARIES"
# msg.sender is not an account stored in the contract
_UNPRIVILEGED = Frame(OTHER_CALLER, "access:")
_MSG_SENDER = SolidityVariableComposed("msg.sender")


def _summaries(function: Function) -> EffectSummaries:
    context = function.compilation_unit.context
    summaries = context.get(KEY_SUMMARIES)
    if not isinstance(summaries, EffectSummaries):
        summaries = EffectSummaries()
        context[KEY_SUMMARIES] = summaries
    return summaries


def _is_fixed_address(value: object) -> bool:
    return isinstance(value, StateVariable) and (value.is_immutable or value.is_constant)


def _compares_sender_with_fixed_address(function: Function) -> bool:
    """A condition of function, its modifiers or callees is `msg.sender == A` (or !=) with A
    an immutable or constant."""
    for node in function.all_nodes():
        if not node.is_conditional(include_loop=False):
            continue
        for ir in node.irs:
            if not isinstance(ir, Binary):
                continue
            if ir.type not in (BinaryType.EQUAL, BinaryType.NOT_EQUAL):
                continue
            operands = (ir.variable_left, ir.variable_right)
            if _MSG_SENDER in operands and any(_is_fixed_address(v) for v in operands):
                return True
    return False


def is_caller_restricted(function: Function) -> bool:
    """Whether only a privileged account can complete function."""
    summary = _summaries(function).entry_summary(function, {}, _UNPRIVILEGED)
    if not summary.reachable:
        return True
    return _compares_sender_with_fixed_address(function)
