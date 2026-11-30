from pathlib import Path

from slither.core.declarations import Function
from slither.printers.abstract_printer import AbstractPrinter
from slither.utils.output import Output


class CFG(AbstractPrinter):
    ARGUMENT = "cfg"
    HELP = "Export the CFG of each functions"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#cfg"

    def output(self, filename: str) -> Output:
        """
        filename is not used
        Args:
            filename(string)
        """

        functions: list[tuple[str, Function]] = [
            (f"{contract.name}-{function.full_name}", function)
            for contract in self.contracts
            for function in contract.functions + list(contract.modifiers)
        ]
        functions += [
            (function.full_name, function)
            for unit in self.slither.compilation_units
            for function in unit.functions_top_level
        ]

        info = ""
        all_files = []
        for name, function in functions:
            new_filename = f"{filename}-{name}.dot" if filename else f"{name}.dot"
            info += f"Export {new_filename}\n"
            content = function.slithir_cfg_to_dot_str()
            Path(new_filename).write_text(content, encoding="utf8")
            all_files.append((new_filename, content))

        self.info(info)

        res = self.generate_output(info)
        for filename_result, content in all_files:
            res.add_file(filename_result, content)
        return res
