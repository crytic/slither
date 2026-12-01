from slither.utils.source_mapping import get_definition
from tests.utils import find_contract, find_function

# Two-byte and three-byte characters before the declarations: offsets are in bytes
SOURCE = """
// prix en €, déjà vérifié
contract C {
    // ünïcödé ✓
    function f() external {}
}
"""


def test_definition_offsets_are_bytes(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.19") as slither:
        source = SOURCE.encode("utf8")
        for declaration in (find_contract(slither, "C"), find_function(slither, "f")):
            definition = get_definition(declaration, slither.crytic_compile)
            assert source[definition.start :].startswith(declaration.name.encode("utf8"))
