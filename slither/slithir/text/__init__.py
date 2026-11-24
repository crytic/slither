"""SlithIR textual format: print SlithIR, parse it back, and build Slither objects from it.

See docs/src/slithir_text_format.md for the grammar.
"""

from slither.slithir.text.builder import build_compilation_unit, load_slithir_file
from slither.slithir.text.compare import compare_compilation_units
from slither.slithir.text.parser import parse_text
from slither.slithir.text.printer import print_compilation_unit, print_function

__all__ = [
    "build_compilation_unit",
    "compare_compilation_units",
    "load_slithir_file",
    "parse_text",
    "print_compilation_unit",
    "print_function",
]
