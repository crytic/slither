"""
Reentrancy detection: state read before an external call and written after it,
while a reentrant call can use it (see slither.analyses.reentrancy)
"""

from slither.detectors.abstract_detector import DetectorClassification
from slither.detectors.reentrancy.stale_state import StaleStateReentrancy
from slither.detectors.reentrancy.hazard_output import TRUSTED_CALLEES


class ReentrancyReadBeforeWritten(StaleStateReentrancy):
    ARGUMENT = "reentrancy-no-eth"
    HELP = "Reentrancy vulnerabilities (no theft of ethers)"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#reentrancy-vulnerabilities-2"
    )

    WIKI_TITLE = "Reentrancy vulnerabilities"

    # region wiki_description
    WIKI_DESCRIPTION = (
        """
Detection of the [reentrancy bug](https://github.com/trailofbits/not-so-smart-contracts/tree/master/reentrancy).
Do not report reentrancies that involve Ether (see `reentrancy-eth`).

A state variable is reported when the function reads it before an external call and writes
it after the call, and an entry point that can be reentered during the call reads or writes
it (the function itself, or another one in cross-function reentrancy). Internal calls,
library calls and modifiers are followed. An entry point that cannot complete while the
function holds a lock (a mutex, OpenZeppelin's ReentrancyGuard, a transient or assembly
lock) is not a reentrancy target; locks are found by analysis, not by name. A slot read
before and after the call to compute a payment is reported by `reentrancy-eth`. Not reported: writes made only when the call failed, a balance only checked
to be large enough before the call and decreased with checked arithmetic after it, and
reentrant calls that only add to the balance."""
        + TRUSTED_CALLEES
    )
    # endregion wiki_description

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
    function bug(){
        require(not_called);
        if( ! (msg.sender.call() ) ){
            throw;
        }
        not_called = False;
    }
```
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Apply the [`check-effects-interactions` pattern](http://solidity.readthedocs.io/en/v0.4.21/security-considerations.html#re-entrancy)."

    STANDARD_JSON = False

    SENDS_ETH = False
