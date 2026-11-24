"""
Transaction order dependence: an ether transfer whose recipient, amount or condition
depends on state that another user's transaction can change first (SAILFISH's TOD,
see slither.analyses.reentrancy)
"""

from slither.analyses.reentrancy.hazards import OrderDependence, order_dependencies
from slither.analyses.access_path import AccessPath, RemoteRoot, StateRoot
from slither.core.declarations.function_contract import FunctionContract
from slither.detectors.abstract_detector import (
    DETECTOR_INFO,
    AbstractDetector,
    DetectorClassification,
)
from slither.detectors.reentrancy.hazard_output import add_calls_to_result, group_calls
from slither.utils.output import Output


def _variable_name(path: AccessPath, function: FunctionContract) -> str:
    root = path.root
    if isinstance(root, RemoteRoot):
        return root.variable.canonical_name.split(".")[-1]
    if isinstance(root, StateRoot):
        for variable in function.contract.state_variables:
            if variable.canonical_name == root.variable.canonical_name:
                return variable.canonical_name.split(".")[-1]
    return str(root)


class TransactionOrderDependence(AbstractDetector):
    ARGUMENT = "transaction-order-dependence"
    HELP = "Ether transfers depending on state that other users can change first"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#transaction-order-dependence"
    )

    WIKI_TITLE = "Transaction order dependence"

    # region wiki_description
    WIKI_DESCRIPTION = """
Detects ether transfers whose recipient, amount or execution depends on state variables that
another user can write in a transaction of their own. By ordering their transaction first
(front-running), that user changes who receives the ether or how much is sent. Functions that
only a stored privileged address can call (`msg.sender == owner`) are trusted and not
reported as writers."""
    # endregion wiki_description

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Splitter {
    mapping(address => uint256) splits;

    function reserve(address user, uint256 amount) public {
        splits[user] = amount;
    }

    function splitFunds() public {
        payable(msg.sender).transfer(splits[msg.sender]);
    }
}
```
Bob sees Alice's `splitFunds` transaction in the mempool and front-runs it with
`reserve(alice, 0)`: Alice receives nothing."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = """Restrict who can write the state used by ether transfers, or let
the user commit to the expected value (for example, pass the expected amount and check it)."""

    STANDARD_JSON = False

    def _detect(self) -> list[Output]:
        results = []
        dependencies = order_dependencies(self.compilation_unit)
        for function, by_call in sorted(dependencies.items(), key=lambda i: i[0].canonical_name):
            if by_call:
                results.append(self._result(function, list(by_call.values())))
        return results

    def _result(self, function: FunctionContract, dependencies: list[OrderDependence]) -> Output:
        calls = group_calls(d.call_id for d in dependencies)
        writers: dict[str, set[FunctionContract]] = {}
        for dependence in dependencies:
            for path, functions in dependence.paths.items():
                writers.setdefault(_variable_name(path, function), set()).update(functions)
        info: DETECTOR_INFO = ["Transaction order dependence in ", function, ":\n"]
        info += ["\tEther transfers:\n"]
        for node, inner in calls:
            info += ["\t- ", node, "\n"]
            for other in inner:
                if other != node:
                    info += ["\t\t- ", other, "\n"]
        info += ["\tdepend on state variables that other users can write first:\n"]
        for name in sorted(writers):
            info += [f"\t- {name}, written by:\n"]
            for writer in sorted(writers[name], key=str):
                info += ["\t\t- ", writer, "\n"]
        res = self.generate_result(info)
        res.add(function)
        add_calls_to_result(res, calls, calls)
        for name in sorted(writers):
            for writer in sorted(writers[name], key=str):
                res.add(writer, {"underlying_type": "writer", "variable_name": name})
        return res
