"""
Module detecting state variables initializing from an immediate function call (prior to constructor run).
"""

from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.variables.state_variable import StateVariable
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output
from slither.slithir.operations import HighLevelCall, InternalCall, Operation
from slither.utils import shadow


def _reads_state_or_calls(ir: Operation) -> bool:
    """Whether ir reads a non-constant state variable or calls a non-pure function"""
    if any(isinstance(read, StateVariable) and not read.is_constant for read in ir.read):
        return True
    called: object = None
    if isinstance(ir, InternalCall):
        called = ir.function
    elif isinstance(ir, HighLevelCall):
        called = ir.called_function
    return isinstance(called, Function) and not called.pure


def detect_function_init_state_vars(contract: Contract) -> list[StateVariable]:
    """
    Detect any state variables that are initialized from an immediate function call (prior to constructor run).
    :param contract: The contract to detect state variable definitions for.
    :return: A list of all state variables defined in the given contract that meet the specified criteria.
    """
    results = []

    # Loop for each state variable explicitly defined in this contract.
    for state_variable in contract.variables:
        # Skip this variable if it is inherited and not explicitly defined in this contract definition.
        if state_variable.contract != contract:
            continue

        found = any(_reads_state_or_calls(ir) for ir in state_variable.initializer_irs)
        if shadow.ENABLED:
            old = shadow.old_function_init(state_variable)
            shadow.report("function-init-state", found, old, state_variable)
        if found:
            results.append(state_variable)

    return results


class FunctionInitializedState(AbstractDetector):
    """
    State variables initializing from an immediate function call (prior to constructor run).
    """

    SCOPE = Scope.CONTRACTS
    ARGUMENT = "function-init-state"
    HELP = "Function initializing state variables"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#function-initializing-state"
    )

    WIKI_TITLE = "Function Initializing State"
    WIKI_DESCRIPTION = "Detects the immediate initialization of state variables through function calls that are not pure/constant, or that use non-constant state variable."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract StateVarInitFromFunction {

    uint public v = set(); // Initialize from function (sets to 77)
    uint public w = 5;
    uint public x = set(); // Initialize from function (sets to 88)
    address public shouldntBeReported = address(8);

    constructor(){
        // The constructor is run after all state variables are initialized.
    }

    function set() public  returns(uint)  {
        // If this function is being used to initialize a state variable declared
        // before w, w will be zero. If it is declared after w, w will be set.
        if(w == 0) {
            return 77;
        }

        return 88;
    }
}
```
In this case, users might intend a function to return a value a state variable can initialize with, without realizing the context for the contract is not fully initialized.
In the example above, the same function sets two different values for state variables because it checks a state variable that is not yet initialized in one case, and is initialized in the other.
Special care must be taken when initializing state variables from an immediate function call so as not to incorrectly assume the state is initialized.
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Remove any initialization of state variables via non-constant state variables or function calls. If variables must be set upon contract deployment, locate initialization in the constructor instead."

    def visit_contract(self, contract: Contract) -> list[Output]:
        """
        Detect state variables defined from an immediate function call (pre-contract deployment).

        Recursively visit the calls
        Returns:
            list: {'vuln', 'filename,'contract','func', 'shadow'}

        """
        results: list[Output] = []
        state_variables = detect_function_init_state_vars(contract)
        if state_variables:
            for state_variable in state_variables:
                info: DETECTOR_INFO = [
                    state_variable,
                    " is set pre-construction with a non-constant function or state variable:\n",
                ]
                info += [f"\t- {state_variable.expression}\n"]
                json = self.generate_result(info)
                results.append(json)
        return results
