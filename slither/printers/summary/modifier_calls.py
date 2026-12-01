"""
Module printing summary of the contract
"""

from slither.core.declarations import Function
from slither.printers.abstract_printer import AbstractPrinter
from slither.utils.output import Output
from slither.utils.myprettytable import MyPrettyTable
from slither.core.declarations.binding import CallKind


class Modifiers(AbstractPrinter):
    ARGUMENT = "modifiers"
    HELP = "Print the modifiers called by each function"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#modifiers"

    def output(self, filename: str) -> Output:
        """
        filename is not used
        Args:
            filename(string)
        """

        all_txt = ""
        all_tables = []

        for contract in self.compilation_unit.contracts_derived:
            txt = f"\nContract {contract.name}"
            table = MyPrettyTable(["Function", "Modifiers"])
            for function in contract.functions:
                # The functions initializing state variables are no source functions (crytic/slither#865)
                if function.is_constructor_variables:
                    continue
                modifiers = function.modifiers
                for call in function.all_calls():
                    target = call.target
                    inline = call.kind is CallKind.INTERNAL or call.kind is CallKind.LIBRARY
                    if inline and isinstance(target, Function):
                        modifiers += target.modifiers
                table.add_row([function.name, sorted([m.name for m in set(modifiers)])])
            txt += "\n" + str(table)
            self.info(txt)
            all_txt += txt
            all_tables.append((contract.name, table))

        res = self.generate_output(all_txt)
        for name, table in all_tables:
            res.add_pretty_table(table, name)

        return res
