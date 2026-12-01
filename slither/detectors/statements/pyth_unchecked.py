from slither.core.declarations import Contract, Function
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DETECTOR_INFO,
)
from slither.utils.output import Output
from slither.slithir.operations import Member, Binary, Assignment
from slither.core.cfg.node import Node
from slither.core.variables import Variable
from slither.slithir.operations import HighLevelCall


class PythUnchecked(AbstractDetector):
    """
    Documentation: This detector finds deprecated Pyth function calls
    """

    SCOPE = Scope.DERIVED_CONTRACTS

    # To be overridden in the derived class
    PYTH_FUNCTIONS = []
    PYTH_FIELD = ""

    def _is_checked(
        self, caller: Function, call_node: Node, return_variable: Variable | None
    ) -> bool:
        possible_unchecked_variable_ir = None
        nodes = call_node.sons
        visited = set()
        while nodes:
            next_node = nodes[0]
            nodes = nodes[1:]

            for node_ir in caller.operations_at(next_node):
                # We are accessing the unchecked_var field of the returned Price struct
                if (
                    isinstance(node_ir, Member)
                    and node_ir.variable_left == return_variable
                    and node_ir.variable_right.name == self.PYTH_FIELD
                ):
                    possible_unchecked_variable_ir = node_ir.lvalue
                # We assume that if unchecked_var happens to be inside a binary operation is checked
                if (
                    isinstance(node_ir, Binary)
                    and possible_unchecked_variable_ir is not None
                    and possible_unchecked_variable_ir in node_ir.read
                ):
                    return True

            if next_node not in visited:
                visited.add(next_node)
                for son in next_node.sons:
                    if son not in visited:
                        nodes.append(son)
        return False

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        for call in contract.all_calls():
            ir = call.operation
            target_contract = call.target_contract
            if not isinstance(ir, HighLevelCall) or target_contract is None:
                continue
            if target_contract.name != "IPyth" or ir.function_name not in self.PYTH_FUNCTIONS:
                continue
            # We know for sure the last IR in the node is an Assignment operation of the TMP variable. Example:
            # 	Expression: price = pyth.getEmaPriceNoOlderThan(id,age)
            #   IRs:
            #      TMP_0(PythStructs.Price) = HIGH_LEVEL_CALL, dest:pyth(IPyth), function:getEmaPriceNoOlderThan, arguments:['id', 'age']
            #      price(PythStructs.Price) := TMP_0(PythStructs.Price)
            last_ir = ir.node.irs[len(ir.node.irs) - 1]
            assert isinstance(last_ir, Assignment)
            if self._is_checked(call.caller, ir.node, last_ir.lvalue):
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
