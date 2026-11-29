"""
Print the SlithIR of every function, in the SlithIR text format
"""

from slither.printers.abstract_printer import AbstractPrinter
from slither.slithir.text.printer import print_compilation_unit
from slither.utils.output import Output


class PrinterSlithIR(AbstractPrinter):
    ARGUMENT = "slithir"
    HELP = "Print the slithIR representation of the functions"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#slithir"

    def output(self, filename: str) -> Output:
        """
        Args:
            filename: not used
        """
        txt = "\n".join(print_compilation_unit(u) for u in self.slither.compilation_units)
        self.info(txt)
        return self.generate_output(txt)
