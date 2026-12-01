"""Whether a function is restricted to privileged callers.

A function is caller-restricted when an arbitrary caller cannot complete it: every path
reverts on a condition comparing msg.sender (or a value returned from it, such as
`_msgSender()`) with an address read from storage. This reuses the symbolic evaluation
of the reentrancy analysis (slither.analyses.reentrancy.effects), run in the frame of a
caller that is not a privileged account (an address read from storage, an immutable or
a constant address); it follows internal calls, their returns and modifiers.
"""

from slither.analyses.manager import Analysis
from slither.analyses.access_path import OTHER_CALLER
from slither.analyses.reentrancy.effects import EffectSummaries, Frame
from slither.core.declarations.function import Function

# msg.sender is not an account stored in the contract
_UNPRIVILEGED = Frame(OTHER_CALLER, "access:")


# The symbolic evaluation of the functions in the frame of an unprivileged caller, each
# function evaluated when first asked
ACCESS_CONTROL: Analysis[EffectSummaries] = Analysis(
    "access-control", lambda _unit: EffectSummaries()
)


def _summaries(function: Function) -> EffectSummaries:
    return function.compilation_unit.analyses.get(ACCESS_CONTROL)


def is_caller_restricted(function: Function) -> bool:
    """Whether only a privileged account can complete function."""
    return not _summaries(function).entry_summary(function, {}, _UNPRIVILEGED).reachable
