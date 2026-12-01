"""
Module detecting uninitialized function pointer calls in constructors
"""

from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    make_solc_versions,
    DETECTOR_INFO,
)
from slither.slithir.operations import Assignment, Index, InternalDynamicCall, Member
from slither.slithir.utils.ssa_form import BlockParameter
from slither.slithir.variables import LocalIRVariable
from slither.core.cfg.node import Node
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.variables.variable import Variable
from slither.slithir.variables.state_variable import StateIRVariable
from slither.utils.output import Output


def _may_be_uninitialized(function: Function, value: object, seen: set[object]) -> bool:
    """Whether the SSA value may still be the zero of its declaration: a local version no
    step defines, a state variable without initializer as the constructor receives it, a field
    of such a value, or a merge or copy of one."""
    if not isinstance(value, Variable) or value in seen:
        return False
    seen.add(value)
    step = function.ssa_definition(value)
    if step is None:
        return isinstance(value, LocalIRVariable) and value.index == 0
    if isinstance(step, BlockParameter):
        if step.is_entry:
            return isinstance(value, StateIRVariable) and not value.non_ssa_version.initializer_irs
        return any(_may_be_uninitialized(function, incoming, seen) for incoming in step.read)
    if isinstance(step, (Member, Index)):
        return _may_be_uninitialized(function, step.variable_left, seen)
    if isinstance(step, Assignment):
        return _may_be_uninitialized(function, step.rvalue, seen)
    return False


def _is_vulnerable(function: Function, node: Node) -> bool:
    """Whether node calls a function pointer that may not be initialized"""
    return any(
        _may_be_uninitialized(function, ir.function, set())
        for ir in node.irs_ssa_of(InternalDynamicCall)
    )


class UninitializedFunctionPtrsConstructor(AbstractDetector):
    """
    Uninitialized function pointer calls in constructors
    """

    SCOPE = Scope.CONTRACTS
    ARGUMENT = "uninitialized-fptr-cst"
    HELP = "Uninitialized function pointer calls in constructors"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#uninitialized-function-pointers-in-constructors"
    WIKI_TITLE = "Uninitialized function pointers in constructors"
    WIKI_DESCRIPTION = "solc versions `0.4.5`-`0.4.25` and `0.5.0`-`0.5.7` contain a compiler bug leading to unexpected behavior when calling uninitialized function pointers in constructors."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract bad0 {

  constructor() public {
    /* Uninitialized function pointer */
    function(uint256) internal returns(uint256) a;
    a(10);
  }

}
```
The call to `a(10)` will lead to unexpected behavior because function pointer `a` is not initialized in the constructor."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        "Initialize function pointers before calling. Avoid function pointers if possible."
    )

    VULNERABLE_SOLC_VERSIONS = make_solc_versions(4, 5, 25) + make_solc_versions(5, 0, 7)

    @staticmethod
    def _detect_uninitialized_function_ptr_in_constructor(
        contract: Contract,
    ) -> list[Node]:
        """
        Detect uninitialized function pointer calls in constructors
        :param contract: The contract of interest for detection
        :return: A list of nodes with uninitialized function pointer calls in the constructor of given contract
        """
        results: list[Node] = []
        constructor = contract.constructors_declared
        if constructor:
            results = [node for node in constructor.nodes if _is_vulnerable(constructor, node)]
        return results

    def visit_contract(self, contract: Contract) -> list[Output]:
        """
        Detect uninitialized function pointer calls in constructors of contracts
        Returns:
            list: ['uninitialized function pointer calls in constructors']
        """
        results: list[Output] = []
        contract_info: DETECTOR_INFO = ["Contract ", contract, " \n"]
        nodes = self._detect_uninitialized_function_ptr_in_constructor(contract)
        for node in nodes:
            node_info: DETECTOR_INFO = [
                "\t ",
                node,
                " is an uninitialized function pointer call in a constructor\n",
            ]
            json = self.generate_result(contract_info + node_info)
            results.append(json)
        return results
