from collections.abc import Sequence

from slither.core.declarations import SolidityFunction, Function
from slither.core.declarations.contract import Contract
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output
from slither.core.declarations.binding import CallKind


def _has_initializing_protection(functions: Sequence[Function]) -> bool:
    # Detects "initializer" constructor modifiers and "_disableInitializers()" constructor internal calls
    # https://docs.openzeppelin.com/upgrades-plugins/1.x/writing-upgradeable#initializing_the_implementation_contract

    for f in functions:
        for m in f.modifiers:
            if m.name == "initializer":
                return True
        for call in f.all_calls():
            target = call.target
            if call.kind is CallKind.INTERNAL and target is not None:
                if target.name == "_disableInitializers":
                    return True

    # to avoid future FPs in different modifier + function naming implementations, we can also implement a broader check for state var "_initialized" being written to in the constructor
    #   though this is still subject to naming false positives...
    return False


_WHITELISTED_MODIFIERS = {"onlyProxy", "onlyDelegateCall"}


def _whitelisted_modifiers(f: Function) -> bool:
    # The onlyProxy / onlyDelegateCall modifiers prevent calling the implementation contract
    # directly (the call must go through delegatecall via the proxy).
    #  https://github.com/OpenZeppelin/openzeppelin-contracts-upgradeable/blob/3dec82093ea4a490d63aab3e925fed4f692909e8/contracts/proxy/utils/UUPSUpgradeable.sol#L38-L42
    return not any(m.name in _WHITELISTED_MODIFIERS for m in f.modifiers)


def _can_be_destroyed(contract: Contract) -> list[Function]:
    """The entry points that can delegatecall or selfdestruct when the implementation is
    called directly: onlyProxy / onlyDelegateCall functions cannot (crytic/slither#1646)"""
    targets = []
    for f in filter(_whitelisted_modifiers, contract.functions_entry_points):
        found = False
        for ir in f.all_low_level_calls():
            if ir.function_name in ["delegatecall", "callcode"]:
                targets.append(f)
                found = True
                break

        if not found:
            for ir in f.all_solidity_calls():
                if ir.function in [
                    SolidityFunction("suicide(address)"),
                    SolidityFunction("selfdestruct(address)"),
                ]:
                    targets.append(f)
                    break

    return targets


def _initialize_functions(contract: Contract) -> list[Function]:
    return list(
        filter(
            _whitelisted_modifiers,
            [
                f
                for f in contract.functions
                if any((m.name in ["initializer", "reinitializer"]) for m in f.modifiers)
            ],
        )
    )


class UnprotectedUpgradeable(AbstractDetector):
    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "unprotected-upgrade"
    HELP = "Unprotected upgradeable contract"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#unprotected-upgradeable-contract"

    WIKI_TITLE = "Unprotected upgradeable contract"
    WIKI_DESCRIPTION = """Detects logic contract that can be destructed."""

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Buggy is Initializable{
    address payable owner;

    function initialize() external initializer{
        require(owner == address(0));
        owner = msg.sender;
    }
    function kill() external{
        require(msg.sender == owner);
        selfdestruct(owner);
    }
}
```
Buggy is an upgradeable contract. Anyone can call initialize on the logic contract, and destruct the contract.
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        """Add a constructor to ensure `initialize` cannot be called on the logic contract."""
    )

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        if contract.is_upgradeable:
            if not _has_initializing_protection(contract.constructors):
                functions_that_can_destroy = _can_be_destroyed(contract)
                if functions_that_can_destroy:
                    initialize_functions = _initialize_functions(contract)

                    vars_init_ = [
                        init.all_state_variables_written() for init in initialize_functions
                    ]
                    vars_init = [item for sublist in vars_init_ for item in sublist]

                    vars_init_in_constructors_ = [
                        f.all_state_variables_written() for f in contract.constructors
                    ]
                    vars_init_in_constructors = [
                        item for sublist in vars_init_in_constructors_ for item in sublist
                    ]
                    if vars_init and (set(vars_init) - set(vars_init_in_constructors)):
                        info: DETECTOR_INFO = [
                            contract,
                            " is an upgradeable contract that does not protect its initialize functions: ",
                        ]
                        info += initialize_functions
                        info += [
                            ". Anyone can delete the contract with: ",
                        ]
                        info += functions_that_can_destroy

                        res = self.generate_result(info)
                        results.append(res)
        return results
