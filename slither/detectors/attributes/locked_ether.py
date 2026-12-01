"""
Check if ethers are locked in the contract
"""

from slither.core.declarations import Contract, Function, SolidityFunction
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import (
    HighLevelCall,
    LowLevelCall,
    Send,
    Transfer,
    NewContract,
    LibraryCall,
    InternalCall,
    SolidityCall,
    Operation,
)
from slither.slithir.variables import Constant
from slither.core.variables.variable import Variable
from slither.utils.output import Output


# The Yul builtins that may send ether, with the index of their value argument
_YUL_VALUE_ARGUMENT = {
    SolidityFunction("callcode(uint256,uint256,uint256,uint256,uint256,uint256,uint256)"): 2,
    SolidityFunction("call(uint256,uint256,uint256,uint256,uint256,uint256,uint256)"): 2,
    SolidityFunction("create(uint256,uint256,uint256)"): 0,
    SolidityFunction("create2(uint256,uint256,uint256,uint256)"): 0,
}
# Code run by delegatecall can send the ether of the calling contract
_YUL_DELEGATECALL = SolidityFunction(
    "delegatecall(uint256,uint256,uint256,uint256,uint256,uint256)"
)


def _calls_selfdestruct(function: Function) -> bool:
    calls = [ir.function.name for ir in function.solidity_calls]
    return "suicide(address)" in calls or "selfdestruct(address)" in calls


def _can_send_ether(ir: Operation) -> bool:
    if isinstance(ir, (Send, Transfer, HighLevelCall, LowLevelCall, NewContract)):
        if ir.call_value and ir.call_value != 0:
            return True
    if isinstance(ir, LowLevelCall) and ir.function_name in ["delegatecall", "callcode"]:
        return True
    if isinstance(ir, SolidityCall) and ir.call_value is not None:
        # The value of a contract Vyper creates (raw_create(..., value=v))
        return not isinstance(ir.call_value, Constant) or ir.call_value.value != 0
    if isinstance(ir, SolidityCall) and ir.function == _YUL_DELEGATECALL:
        return True
    if isinstance(ir, SolidityCall) and ir.function in _YUL_VALUE_ARGUMENT:
        value = ir.arguments[_YUL_VALUE_ARGUMENT[ir.function]]
        return not isinstance(value, Constant) or value.value != 0
    return False


def _sends_ether(function: Function) -> bool:
    return any(_can_send_ether(ir) for node in function.nodes for ir in node.irs)


def _followed_callees(function: Function) -> list[Function | Variable | None]:
    """Internal and library callees, to follow library code too."""
    return [
        ir.function
        for node in function.nodes
        for ir in node.irs
        if isinstance(ir, (InternalCall, LibraryCall))
    ]


class LockedEther(AbstractDetector):
    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "locked-ether"
    HELP = "Contracts that lock ether"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#contracts-that-lock-ether"

    WIKI_TITLE = "Contracts that lock Ether"
    WIKI_DESCRIPTION = """Contract with a `payable` function callable after deployment, but without
a withdrawal capacity.

A payable constructor alone does not lock ether: it receives ether only from the deployer, in the
deployment transaction (it is often a gas optimization). Ether forced into a contract
(`selfdestruct`, block rewards) is not considered."""

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
pragma solidity 0.4.24;
contract Locked{
    function receive() payable public{
    }
}
```
Every Ether sent to `Locked` will be lost."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Remove the payable attribute or add a withdraw function."

    @staticmethod
    def do_no_send_ether(contract: Contract) -> bool:
        functions = contract.all_functions_called
        to_explore = functions
        explored = []
        while to_explore:
            functions = to_explore
            explored += to_explore
            to_explore = []
            for function in functions:
                if _calls_selfdestruct(function) or _sends_ether(function):
                    return False
                to_explore += [f for f in _followed_callees(function) if f not in explored]

        return True

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        if contract.is_signature_only():
            return results
        funcs_payable = [
            function
            for function in contract.functions
            if function.payable and not function.is_constructor
        ]
        if funcs_payable:
            if self.do_no_send_ether(contract):
                info: DETECTOR_INFO = ["Contract locking ether found:\n"]
                info += ["\tContract ", contract, " has payable functions:\n"]
                for function in funcs_payable:
                    info += ["\t - ", function, "\n"]
                info += "\tBut does not have a function to withdraw the ether\n"

                json = self.generate_result(info)

                results.append(json)
        return results
