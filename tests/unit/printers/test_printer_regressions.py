"""Regressions for printer bugs found while typing slither/printers."""

from slither.printers.summary.declaration import Declaration
from slither.printers.summary.require_calls import RequireOrAssert
from slither.printers.summary.when_not_paused import PrinterWhenNotPaused

PAUSABLE = """
contract Pausable {
    bool paused;
    uint counter;

    modifier whenNotPaused() {
        require(!paused);
        _;
    }

    function _bump() internal {
        counter += 1;
    }

    function guarded() external whenNotPaused {
        _bump();
    }

    function unguarded() external {
        _bump();
    }
}
"""

WITH_STRUCT = """
contract WithStruct {
    struct Point {
        uint x;
        uint y;
    }

    Point origin;

    function get() external view returns (uint) {
        return origin.x;
    }
}
"""


def _run_printer(slither, printer_class):
    slither.register_printer(printer_class)
    printer = slither._printers[-1]
    return printer.output("")


def test_not_pausable_printer_with_internal_calls(slither_from_solidity_source) -> None:
    # _use_modifier called isinstance() with three arguments: TypeError on any internal call
    with slither_from_solidity_source(PAUSABLE) as slither:
        output = _run_printer(slither, PrinterWhenNotPaused)
        rows = {row[0]: row[1] for row in output.elements[0]["name"]["content"]["rows"]}
        assert rows["guarded()"] == "X"
        assert rows["unguarded()"] == ""


def test_declaration_printer_with_struct(slither_from_solidity_source) -> None:
    # Structures printed the raw text get_definition attached to its Source (an attribute Source
    # does not declare) instead of the declaration's location, as for every other kind
    with slither_from_solidity_source(WITH_STRUCT) as slither:
        output = _run_printer(slither, Declaration)
        description = output.data["description"]
        struct_part = description.split("## Structures")[1]
        declaration_line = next(
            line for line in struct_part.splitlines() if "- Declaration:" in line
        )
        assert "#" in declaration_line  # file#line (start - end)
        assert "uint x" not in declaration_line


LOWERED_REQUIRE = """
contract Guarded {
    address owner;
    uint x;

    function check(uint a) internal returns (bool) {
        x = a;
        return a > 1;
    }

    function f(uint a) external {
        require(msg.sender == owner && check(a), "no");
    }
}
"""


def test_require_printer_prints_the_condition_as_written(slither_from_solidity_source) -> None:
    # `&&` with a call on its right is lowered to a temporary, which the printer printed
    with slither_from_solidity_source(LOWERED_REQUIRE, "0.8.19") as slither:
        output = _run_printer(slither, RequireOrAssert)
        rows = {row[0]: row[1] for row in output.elements[0]["name"]["content"]["rows"]}
        assert rows["f"] == 'require(bool,string)(msg.sender == owner && check(a),"no")'
