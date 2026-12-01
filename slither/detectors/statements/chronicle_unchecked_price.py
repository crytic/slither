from slither.core.declarations import Contract, Function
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output
from slither.slithir.operations import HighLevelCall, Unpack
from slither.utils.value_checks import copies, is_checked, ssa_call


_ORACLE_READ_FUNCTIONS = (
    "read",
    "tryRead",
    "readWithAge",
    "tryReadWithAge",
    "latestAnswer",
    "latestRoundData",
)


class ChronicleUncheckedPrice(AbstractDetector):
    """
    Documentation: This detector finds calls to Chronicle oracle where the returned price is not checked
    https://docs.chroniclelabs.org/Resources/FAQ/Oracles#how-do-i-check-if-an-oracle-becomes-inactive-gets-deprecated
    """

    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "chronicle-unchecked-price"
    HELP = "Detect when Chronicle price is not checked."
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#chronicle-unchecked-price"

    WIKI_TITLE = "Chronicle unchecked price"
    WIKI_DESCRIPTION = "Chronicle oracle is used and the price returned is not checked to be valid. For more information https://docs.chroniclelabs.org/Resources/FAQ/Oracles#how-do-i-check-if-an-oracle-becomes-inactive-gets-deprecated."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract C {
    IChronicle chronicle;

    constructor(address a) {
        chronicle = IChronicle(a);
    }

    function bad() public {
        uint256 price = chronicle.read();
    }
```
The `bad` function gets the price from Chronicle by calling the read function however it does not check if the price is valid."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Validate that the price returned by the oracle is valid."

    @staticmethod
    def _is_price_checked(function: Function, ir: HighLevelCall) -> bool:
        """Whether the value the call of function (a binding) returns, or its validity flag,
        is checked"""
        ssa = ssa_call(ir)
        if ssa.lvalue is None:
            return False
        if ir.function_name in ("read", "latestAnswer"):
            return is_checked(function, ssa.lvalue)
        # The item of the tuple to check
        # readWithAge : value
        # tryRead/tryReadWithAge : isValid
        # latestRoundData : the second item
        index = 1 if ir.function_name == "latestRoundData" else 0
        return any(
            isinstance(step, Unpack) and step.index == index and is_checked(owner, step.lvalue)
            for owner, returned in copies(function, ssa.lvalue)
            for step in owner.ssa_uses(returned)
        )

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        calls = [call for call in contract.all_calls() if call.is_high_level]
        for call in sorted(calls, key=lambda c: (c.node.node_id, c.caller.full_name)):
            ir = call.operation
            target_contract = call.target_contract
            if not isinstance(ir, HighLevelCall) or target_contract is None:
                continue
            if target_contract.name not in ("IScribe", "IChronicle"):
                continue
            if ir.function_name not in _ORACLE_READ_FUNCTIONS:
                continue
            if self._is_price_checked(call.caller, ir):
                continue
            info: DETECTOR_INFO = [
                "Chronicle price is not checked to be valid in ",
                call.caller,
                "\n\t- ",
                ir.node,
                "\n",
            ]
            results.append(self.generate_result(info))
        return results
