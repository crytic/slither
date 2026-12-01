from slither.core.declarations import Contract, Function
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output
from slither.slithir.operations import Binary, Assignment, Unpack, SolidityCall, HighLevelCall
from slither.slithir.operations.operation import Operation
from slither.core.variables import Variable
from slither.core.declarations.solidity_variables import SolidityFunction
from slither.core.cfg.node import Node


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
    def _is_check_of(node_ir: Operation, var_to_check: Variable) -> bool:
        if isinstance(node_ir, Binary):
            return var_to_check in node_ir.read
        # This case is for tryRead and tryReadWithAge
        # if the isValid boolean is checked inside a require(isValid)
        return (
            isinstance(node_ir, SolidityCall)
            and node_ir.function
            in (
                SolidityFunction("require(bool)"),
                SolidityFunction("require(bool,string)"),
                SolidityFunction("require(bool,error)"),
            )
            and var_to_check in node_ir.read
        )

    def _var_is_checked(self, caller: Function, nodes: list[Node], var_to_check: Variable) -> bool:
        visited = set()

        while nodes:
            next_node = nodes[0]
            nodes = nodes[1:]

            if any(self._is_check_of(ir, var_to_check) for ir in caller.operations_at(next_node)):
                return True

            if next_node not in visited:
                visited.add(next_node)
                for son in next_node.sons:
                    if son not in visited:
                        nodes.append(son)
        return False

    @staticmethod
    def _find_returned_variable(ir: HighLevelCall) -> Variable | None:
        """Returns the variable holding the value (or validity flag) returned by the oracle call."""
        function_name = ir.function_name
        if function_name in ("read", "latestAnswer"):
            # We need to iterate the IRs as we are not always sure that the following IR is the assignment
            # for example in case of type conversion it isn't
            for node_ir in ir.node.irs_of(Assignment):
                return node_ir.lvalue
            return None
        # We are interested in the first item of the tuple
        # readWithAge : value
        # tryRead/tryReadWithAge : isValid
        # latestRoundData : the second item
        unpack_index = 1 if function_name == "latestRoundData" else 0
        for node_ir in ir.node.irs_of(Unpack):
            if node_ir.index == unpack_index:
                return node_ir.lvalue
        return None

    def _is_price_checked(self, caller: Function, ir: HighLevelCall) -> bool:
        # If we did not find the variable assignment we know it's not checked
        variable = self._find_returned_variable(ir)
        if variable is None:
            return False
        return self._var_is_checked(caller, ir.node.sons, variable)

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
