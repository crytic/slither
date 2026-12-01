from slither.core.declarations import Contract, Function
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DETECTOR_INFO,
)
from slither.utils.output import Output
from slither.slithir.operations import HighLevelCall, Member
from slither.utils.value_checks import copies, is_checked, ssa_call


class PythUnchecked(AbstractDetector):
    """
    Documentation: This detector finds deprecated Pyth function calls
    """

    SCOPE = Scope.DERIVED_CONTRACTS

    # To be overridden in the derived class
    PYTH_FUNCTIONS = []
    PYTH_FIELD = ""

    def _is_checked(self, function: Function, call: HighLevelCall) -> bool:
        """Whether the PYTH_FIELD of the price the call of function (a binding) returns is
        checked"""
        ssa = ssa_call(call)
        if ssa.lvalue is None:
            return False
        return any(
            isinstance(step, Member)
            and step.variable_left == price
            and step.variable_right.name == self.PYTH_FIELD
            and is_checked(owner, step.lvalue)
            for owner, price in copies(function, ssa.lvalue)
            for step in owner.ssa_uses(price)
        )

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        for call in contract.all_calls():
            ir = call.operation
            target_contract = call.target_contract
            if not isinstance(ir, HighLevelCall) or target_contract is None:
                continue
            if target_contract.name != "IPyth" or ir.function_name not in self.PYTH_FUNCTIONS:
                continue
            if self._is_checked(call.caller, ir):
                continue
            info: DETECTOR_INFO = [
                f"Pyth price {self.PYTH_FIELD} field is not checked in ",
                call.caller,
                "\n\t- ",
                ir.node,
                "\n",
            ]
            results.append(self.generate_result(info))
        return results
