"""Regressions for printer bugs found while typing slither/printers."""

from slither.printers.functions.authorization import PrinterWrittenVariablesAndAuthorization
from slither.printers.summary.data_depenency import DataDependency
from slither.printers.summary.declaration import Declaration
from slither.printers.summary.modifier_calls import Modifiers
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

TWO_CONTRACTS = """
contract First {
    uint a;

    function setA(uint x) external {
        a = x;
    }

    function getA() external view returns (uint) {
        return a;
    }
}

contract Second {
    uint b;

    function setB(uint y) external {
        b = y;
    }
}
"""

MSG_SENDER_HELPER = """
contract Owned {
    address owner;
    uint value;

    function _msgSender() internal view returns (address) {
        return msg.sender;
    }

    function _check() internal view {
        require(_msgSender() == owner);
    }

    function set(uint v) external {
        _check();
        _check();
        value = v;
    }

    function open(uint v) external {
        value = v;
    }

    function _allowed(uint v) internal view returns (bool) {
        return v > value;
    }

    function both(uint v) external {
        require(msg.sender == owner && _allowed(v));
        value = v;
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


def test_data_dependency_printer_tables(slither_from_solidity_source) -> None:
    # The text of every earlier contract was repeated with each contract, and only the last
    # table of each contract reached the output
    with slither_from_solidity_source(TWO_CONTRACTS) as slither:
        output = _run_printer(slither, DataDependency)
        assert output.data["description"].count("Contract First") == 1
        tables = [element["name"]["name"] for element in output.elements]
        assert tables == [
            "First",
            "First.setA(uint256)",
            "First.getA()",
            "Second",
            "Second.setB(uint256)",
        ]


def test_vars_and_auth_protected_column(slither_from_solidity_source) -> None:
    # A check through _msgSender() reads no msg.sender in its node: the Protected column says
    # the function is protected
    with slither_from_solidity_source(MSG_SENDER_HELPER) as slither:
        output = _run_printer(slither, PrinterWrittenVariablesAndAuthorization)
        rows = {row[0]: row[1:] for row in output.elements[0]["name"]["content"]["rows"]}
        assert rows["set"][2] == "yes"
        assert rows["open"][2] == "no"
        assert rows["_msgSender"][1] == "[]"


def test_vars_and_auth_short_circuit_condition(slither_from_solidity_source) -> None:
    # `&&` whose right operand is a call is lowered to control flow: the require node no
    # longer reads msg.sender, the node computing the left operand does
    with slither_from_solidity_source(MSG_SENDER_HELPER) as slither:
        output = _run_printer(slither, PrinterWrittenVariablesAndAuthorization)
        rows = {row[0]: row[1:] for row in output.elements[0]["name"]["content"]["rows"]}
        assert rows["both"][1] == str(["require(bool)(msg.sender == owner && _allowed(v))"])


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


TABLES = """
contract Tables {
    uint public total = 1;
    modifier positive(uint x) { require(x > 0); _; }
    function zeta(uint x) external positive(x) { total = x; }
    function alpha(uint x) external positive(x) { total = x + 1; }
    function mid() external {}
}
"""


def _rows(slither, printer_class) -> list[list]:
    slither.register_printer(printer_class)
    output = slither.run_printers()[-1]
    return output["elements"][0]["name"]["content"]["rows"]


def test_printer_filter_keeps_matching_rows(slither_from_solidity_source) -> None:
    # crytic/slither#2233: --printer-filter keeps the table rows a cell of which matches
    with slither_from_solidity_source(TABLES) as slither:
        slither.printer_filter = "^(alpha|zeta)$"
        rows = _rows(slither, Modifiers)
        assert sorted(row[0] for row in rows) == ["alpha", "zeta"]


def test_printer_sort_orders_rows(slither_from_solidity_source) -> None:
    # crytic/slither#941: --printer-sort sorts the table rows
    with slither_from_solidity_source(TABLES) as slither:
        slither.printer_sort = True
        names = [row[0] for row in _rows(slither, Modifiers)]
        assert names == sorted(names)


def test_printers_skip_state_initializers(slither_from_solidity_source) -> None:
    # crytic/slither#865: the function initializing `total` is no function of the source
    with slither_from_solidity_source(TABLES) as slither:
        names = [row[0] for row in _rows(slither, RequireOrAssert)]
        assert "slitherConstructorVariables" not in names
