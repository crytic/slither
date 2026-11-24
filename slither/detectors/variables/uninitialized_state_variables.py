"""
Module detecting state uninitialized variables
Recursively check the called functions

The heuristic checks:
- state variables including mappings/refs
- LibraryCalls, InternalCalls, InternalDynamicCalls with storage variables

Only analyze "leaf" contracts (contracts that are not inherited by another contract)
"""

from slither.core.declarations import Function
from slither.core.declarations.contract import Contract
from slither.core.variables import Variable
from slither.core.variables.state_variable import StateVariable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import InternalCall, LibraryCall
from slither.slithir.variables import ReferenceVariable
from slither.utils.output import Output


class UninitializedStateVarsDetection(AbstractDetector):
    """
    Constant function detector
    """

    ARGUMENT = "uninitialized-state"
    HELP = "Uninitialized state variables"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#uninitialized-state-variables"

    WIKI_TITLE = "Uninitialized state variables"
    WIKI_DESCRIPTION = "Uninitialized state variables."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Uninitialized{
    address destination;

    function transfer() payable public{
        destination.transfer(msg.value);
    }
}
```
Bob calls `transfer`. As a result, the Ether are sent to the address `0x0` and are lost.
"""
    # endregion wiki_exploit_scenario

    # region wiki_recommendation
    WIKI_RECOMMENDATION = """
Initialize all the variables. If a variable is meant to be initialized to zero, explicitly set it to zero to improve code readability.
"""
    # endregion wiki_recommendation

    # Memoization of _variable_written_in_proxy
    _variables_written_in_proxy_cache: list[str | None] | None = None

    @staticmethod
    def _written_variables(contract: Contract) -> list[Variable]:
        ret: list[Variable] = []

        functions: list[Function] = [*contract.all_functions_called, *contract.modifiers]
        for f in functions:
            for n in f.nodes:
                ret += n.state_variables_written
                for ir in n.irs:
                    if isinstance(ir, (LibraryCall, InternalCall)):
                        idx = 0
                        called = ir.function
                        if isinstance(called, Function):
                            for param in called.parameters:
                                if param.location == "storage":
                                    # If its a storage variable, add either the variable
                                    # Or the variable it points to if its a reference
                                    arg = ir.arguments[idx]
                                    if isinstance(arg, ReferenceVariable):
                                        arg = arg.points_to_origin
                                    if isinstance(arg, Variable):
                                        ret.append(arg)
                                idx = idx + 1

        return ret

    def _variable_written_in_proxy(self) -> list[str | None]:
        if self._variables_written_in_proxy_cache is not None:
            return self._variables_written_in_proxy_cache

        variables_written_in_proxy: list[Variable] = []
        for c in self.compilation_unit.contracts:
            if c.is_upgradeable_proxy:
                variables_written_in_proxy += self._written_variables(c)

        self._variables_written_in_proxy_cache = list({v.name for v in variables_written_in_proxy})
        return self._variables_written_in_proxy_cache

    def _written_variables_in_proxy(self, contract: Contract) -> list[StateVariable]:
        variables: list[StateVariable] = []
        if contract.is_upgradeable:
            variables_name_written_in_proxy = self._variable_written_in_proxy()
            if variables_name_written_in_proxy:
                variables_in_contract = [
                    contract.get_state_variable_from_name(v)
                    for v in variables_name_written_in_proxy
                    if v is not None
                ]
                variables += [v for v in variables_in_contract if v]
        return list(set(variables))

    @staticmethod
    def _read_variables(contract: Contract) -> list[StateVariable]:
        ret: list[StateVariable] = []
        for f in contract.all_functions_called:
            ret += f.state_variables_read
        for m in contract.modifiers:
            ret += m.state_variables_read
        return ret

    def _detect_uninitialized(self, contract: Contract) -> list[tuple[Variable, list[Function]]]:
        written_variables = self._written_variables(contract)
        written_variables += self._written_variables_in_proxy(contract)
        read_variables = self._read_variables(contract)
        return [
            (variable, contract.get_functions_reading_from_variable(variable))
            for variable in contract.state_variables
            if variable not in written_variables
            and not variable.expression
            and variable in read_variables
        ]

    def _detect(self) -> list[Output]:
        """Detect uninitialized state variables

        Recursively visit the calls
        Returns:
            dict: [contract name] = set(state variable uninitialized)
        """
        results: list[Output] = []
        for c in self.compilation_unit.contracts_derived:
            ret = self._detect_uninitialized(c)
            for variable, functions in ret:
                info: DETECTOR_INFO = [variable, " is never initialized. It is used in:\n"]

                for f in functions:
                    info += ["\t- ", f, "\n"]

                json = self.generate_result(info)
                results.append(json)

        return results
