"""
Reentrancy detection: writes after an external call that were not read before it
(see slither.analyses.reentrancy)
"""

from slither.analyses.reentrancy.hazards import CallSiteHazards
from slither.detectors.abstract_detector import DetectorClassification
from slither.detectors.reentrancy.after_call import AfterCallReentrancy, Selection
from slither.detectors.reentrancy.hazard_output import TRUSTED_CALLEES


class ReentrancyBenign(AfterCallReentrancy):
    ARGUMENT = "reentrancy-benign"
    HELP = "Benign reentrancy vulnerabilities"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#reentrancy-vulnerabilities-3"
    )

    WIKI_TITLE = "Reentrancy vulnerabilities"

    # region wiki_description
    WIKI_DESCRIPTION = (
        """
Detection of the [reentrancy bug](https://github.com/trailofbits/not-so-smart-contracts/tree/master/reentrancy).
Only report reentrancy that acts as a double call (see `reentrancy-eth`, `reentrancy-no-eth`)."""
        + TRUSTED_CALLEES
    )
    # endregion wiki_description

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
    function callme(){
        if( ! (msg.sender.call()() ) ){
            throw;
        }
        counter += 1;
    }
```

`callme` contains a reentrancy. The reentrancy is benign because it's exploitation would have the same effect as two consecutive calls."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Apply the [`check-effects-interactions` pattern](http://solidity.readthedocs.io/en/v0.4.21/security-considerations.html#re-entrancy)."

    STANDARD_JSON = False

    def select(self, hazards: CallSiteHazards) -> Selection:
        if not hazards.info.flags.callback:
            return set(), set()
        return set(hazards.benign_writes), set()
