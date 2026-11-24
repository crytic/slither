"""
Print the IR of each compilation unit in the SlithIR text format, which slither can load back
(slither file.slithir) without compiling anything.
"""

from slither.printers.abstract_printer import AbstractPrinter
from slither.slithir.text.printer import print_compilation_unit
from slither.utils.output import Output


class PrinterSlithIRText(AbstractPrinter):
    ARGUMENT = "slithir-text"
    HELP = "Print the slithIR of the compilation units in the loadable SlithIR text format"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#slithir-text"

    def output(self, filename: str) -> Output:
        """
        Args:
            filename: not used
        """
        texts = [print_compilation_unit(unit) for unit in self.slither.compilation_units]
        txt = "\n".join(texts)
        self.info(txt)
        return self.generate_output(txt)
