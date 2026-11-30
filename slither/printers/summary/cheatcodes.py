"""
Cheatcode printer

This printer prints the usage of cheatcode in the code.
"""

from slither.core.declarations import Contract, FunctionContract
from slither.core.expressions import Literal
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.printers.abstract_printer import AbstractPrinter
from slither.utils.source_mapping import source_of
from slither.slithir.operations import HighLevelCall
from slither.utils import output


def _is_foundry_test(contract: Contract) -> bool:
    """Check that the IS_TEST variable is set. (Only works for Foundry)"""
    is_test_var = contract.variables_as_dict.get("IS_TEST", None)
    return isinstance(is_test_var, Variable) and (
        isinstance(is_test_var.expression, Literal) and is_test_var.expression.value == "true"
    )


class CheatcodePrinter(AbstractPrinter):
    ARGUMENT = "cheatcode"

    HELP = """
        Print the usage of (Foundry) cheatcodes in the code.
        For the complete list of Cheatcodes, see https://book.getfoundry.sh/cheatcodes/
    """

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#cheatcode"

    def output(self, filename: str) -> output.Output:
        info: str = ""

        try:
            vm = self.slither.get_contract_from_name("Vm").pop()
        except IndexError:
            return output.Output("No contract named VM found")

        for contract in self.slither.contracts_derived:
            if not _is_foundry_test(contract):
                continue

            found_contract: bool = False
            contract_info: str = ""
            for func in contract.functions_declared:
                function_info = f"\t{func}\n"
                found_function: bool = False
                for node in func.nodes:
                    for op in node.all_slithir_operations():
                        # A cheatcode is an external function of the vm (a getter is public)
                        called = op.called_function if isinstance(op, HighLevelCall) else None
                        if (
                            isinstance(called, FunctionContract)
                            and called.contract == vm
                            and called.visibility == "external"
                        ):
                            found_function = True
                            function_info += (
                                f"\t\t{called.name} - ({source_of(node).to_detailed_str()})\n"
                                f"\t\t{node.source_text}\n\n"
                            )

                if found_function:
                    if found_contract is False:
                        contract_info = f"{contract} ({source_of(contract).filename.short})\n"
                        found_contract = True

                    contract_info += function_info

            if found_contract:
                info += contract_info

        self.info(info)
        res = output.Output(info)
        return res
