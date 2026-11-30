from slither.analyses.data_dependency.data_dependency import is_dependent
from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.core.cfg.node import Node
from slither.core.declarations import Function, Contract, SolidityVariableComposed
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import LowLevelCall, HighLevelCall
from slither.utils.output import Output

_TRANSFERS = ("transfer(address,uint256)", "transferFrom(address,address,uint256)")
_CALLERS = (SolidityVariableComposed("msg.sender"), SolidityVariableComposed("tx.origin"))


def _controlled_calls(function: Function) -> list[Node]:
    """Nodes of the calls whose destination depends on a parameter, msg.sender or tx.origin,
    once per kind of source."""
    nodes: list[Node] = []
    for ir in function.all_slithir_operations():
        if not isinstance(ir, (LowLevelCall, HighLevelCall)):
            continue
        destination = ir.destination
        # A contract destination (library call) has no data dependency
        if not isinstance(destination, (Variable, SolidityVariable)):
            continue
        sources = [any(is_dependent(destination, p, function) for p in function.parameters)]
        sources += [is_dependent(destination, caller, function) for caller in _CALLERS]
        nodes += [ir.node] * sum(sources)
    return nodes


def _detect_token_reentrant(contract: Contract) -> dict[Function, list[Node]]:
    ret: dict[Function, list[Node]] = {}
    for function in contract.functions_entry_points:
        if function.full_name not in _TRANSFERS or not function.parameters:
            continue
        nodes = _controlled_calls(function)
        if nodes:
            ret[function] = nodes
    return ret


class TokenReentrancy(AbstractDetector):
    ANALYSES = (DATA_DEPENDENCY,)
    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "token-reentrancy"
    HELP = "Tokens that are reentrancies unsafe"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#token-reentrant"

    WIKI_TITLE = "Token reentrant"

    # region wiki_description
    WIKI_DESCRIPTION = """
    Tokens that allow arbitrary external call on transfer/transfer (such as ERC223/ERC777) can be exploited on third
    party through a reentrancy."""
    # endregion wiki_description

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
    ```solidity
contract MyToken{
    function transferFrom(address from, address to, uint) public{
        // do some stuff
        from.call("..")
        // do some stuff
    }
}

contract MyDefi{
    function convert(ERC token) public{
        // do some stuff
        token.transferFrom(..)
        //
    }
}
    ```

    `MyDefi` has a reentrancy, but its developers did not think transferFrom could be reentrancy.
    `MyToken` is used in MyDefi. As a result an attacker can exploit the reentrancy."""
    # endregion wiki_exploit_scenario

    # region wiki_recommendation
    WIKI_RECOMMENDATION = """Avoid to have external calls in `transfer`/`transferFrom`.
If you do, ensure your users are aware of the potential issues."""
    # endregion wiki_recommendation

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        vulns = _detect_token_reentrant(contract)
        for function, nodes in vulns.items():
            info: DETECTOR_INFO = [function, " is an reentrancy unsafe token function:\n"]
            for node in nodes:
                info += ["\t-", node, "\n"]
            json = self.generate_result(info)
            results.append(json)
        return results
