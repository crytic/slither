"""
Print the SSA form of the SlithIR of every function, in the SlithIR text format
"""

from slither.printers.abstract_printer import AbstractPrinter
from slither.slithir.text.printer import print_compilation_unit
from slither.utils.output import Output


class PrinterSlithIRSSA(AbstractPrinter):
    ARGUMENT = "slithir-ssa"
    HELP = "Print the SSA form of the slithIR representation of the functions"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#slithir-ssa"

    def output(self, filename: str) -> Output:
        """
        Args:
            filename: not used
        """
        units = self.slither.compilation_units
        txt = "\n".join(print_compilation_unit(u, irs=False, ssa=True) for u in units)
        self.info(txt)
        return self.generate_output(txt)
