"""
Reentrancy detection: writes and events after send, transfer or a call with a gas stipend
(see slither.analyses.reentrancy)
"""

from slither.analyses.reentrancy.hazards import CallSiteHazards
from slither.detectors.abstract_detector import DetectorClassification
from slither.detectors.reentrancy.after_call import AfterCallReentrancy, Selection
from slither.detectors.reentrancy.hazard_output import TRUSTED_CALLEES


class ReentrancyNoGas(AfterCallReentrancy):
    ARGUMENT = "reentrancy-unlimited-gas"
    HELP = "Reentrancy vulnerabilities through send and transfer"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#reentrancy-vulnerabilities-5"
    )

    WIKI_TITLE = "Reentrancy vulnerabilities"

    # region wiki_description
    WIKI_DESCRIPTION = (
        """
Detection of the [reentrancy bug](https://github.com/trailofbits/not-so-smart-contracts/tree/master/reentrancy).
Only report reentrancy that is based on `transfer` or `send`."""
        + TRUSTED_CALLEES
    )
    # endregion wiki_description

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
    function callme(){
        msg.sender.transfer(balances[msg.sender]);
        balances[msg.sender] = 0;
    }
```

`send` and `transfer` do not protect from reentrancies in case of gas price changes."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Apply the [`check-effects-interactions` pattern](http://solidity.readthedocs.io/en/v0.4.21/security-considerations.html#re-entrancy)."

    STANDARD_JSON = False

    def select(self, hazards: CallSiteHazards) -> Selection:
        if not hazards.info.flags.limited_gas:
            return set(), set()
        return set(hazards.limited_gas_writes), set(hazards.events)
