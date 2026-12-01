"""
Module printing summary of the contract
"""

from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.core.declarations import Contract, Function
from slither.printers.abstract_printer import AbstractPrinter
from slither.analyses.data_dependency.data_dependency import get_dependencies, SUPPORTED_TYPES
from slither.slithir.variables import TemporaryVariable, ReferenceVariable
from slither.utils.myprettytable import MyPrettyTable
from slither.utils.output import Output


def _get(v: SUPPORTED_TYPES, c: Contract | Function) -> list[str]:
    return list(
        {
            d.name
            for d in get_dependencies(v, c)
            if not isinstance(d, (TemporaryVariable, ReferenceVariable))
            and d.name is not None
            and d.name != ""
        }
    )


class DataDependency(AbstractPrinter):
    ANALYSES = (DATA_DEPENDENCY,)
    ARGUMENT = "data-dependency"
    HELP = "Print the data dependencies of the variables"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#data-dependencies"

    def output(self, filename: str) -> Output:
        """
        filename is not used
        Args:
            filename(string)
        """

        all_tables = []
        all_txt = ""

        for c in self.contracts:
            txt = f"\nContract {c.name}\n"
            table = MyPrettyTable(["Variable", "Dependencies"])
            for v in c.state_variables:
                assert v.name is not None and v.name != ""
                table.add_row([v.name, sorted(_get(v, c))])
            all_tables.append((c.name, table))

            txt += str(table)

            txt += "\n"
            for f in c.functions_and_modifiers_declared:
                txt += f"\nFunction {f.full_name}\n"
                table = MyPrettyTable(["Variable", "Dependencies"])
                for v in f.variables:
                    table.add_row([str(v.name), sorted(_get(v, f))])
                for v in c.state_variables:
                    table.add_row([v.canonical_name, sorted(_get(v, f))])
                txt += str(table)
                all_tables.append((f.canonical_name, table))
            self.info(txt)

            all_txt += txt

        res = self.generate_output(all_txt)
        for name, table in all_tables:
            res.add_pretty_table(table, name)

        return res
