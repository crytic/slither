"""
Module printing summary of the contract
"""

from slither.printers.abstract_printer import AbstractPrinter
from slither.utils.myprettytable import MyPrettyTable
from slither.utils.output import Output


class VariableOrder(AbstractPrinter):
    ARGUMENT = "variable-order"
    HELP = "Print the storage order of the state variables"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#variable-order"

    def output(self, filename: str) -> Output:
        """
        filename is not used
        Args:
            filename(string)
        """

        txt = ""

        all_tables = []

        for contract in self.compilation_unit.contracts_derived:
            txt += f"\n{contract.name}:\n"
            table = MyPrettyTable(["Name", "Type", "Slot", "Offset", "State"])
            for variable in contract.storage_variables_ordered:
                slot, offset = contract.compilation_unit.storage_layout_of(contract, variable)
                table.add_row(
                    [variable.canonical_name, str(variable.type), slot, offset, "Storage"]
                )
            for variable in contract.transient_variables_ordered:
                slot, offset = contract.compilation_unit.storage_layout_of(contract, variable)
                table.add_row(
                    [variable.canonical_name, str(variable.type), slot, offset, "Transient"]
                )

            all_tables.append((contract.name, table))
            txt += str(table) + "\n"

        self.info(txt)

        res = self.generate_output(txt)
        for name, table in all_tables:
            res.add_pretty_table(table, name)
        return res
