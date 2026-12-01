"""The condition facts of IF and IFLOOP nodes (slither.slithir.utils.conditions)"""

from pathlib import Path

from crytic_compile import CryticCompile

from slither import Slither
from slither.core.cfg.node import NodeType
from slither.slithir.utils.conditions import condition_source, is_negated_condition

SOURCE = """
contract C {
    function f(bool x, uint n) external pure returns (uint r) {
        if (!x) { r = 1; }
        if (x) { r = 2; }
        while (!(n > 3)) { n++; }
    }
}
"""


def test_conditions(tmp_path: Path, solc_binary_path) -> None:
    path = tmp_path / "c.sol"
    path.write_text(SOURCE)
    compilation = CryticCompile(
        path.as_posix(), solc=solc_binary_path("0.8.28"), compile_force_framework="solc"
    )
    (contract,) = Slither(compilation).get_contract_from_name("C")
    (function,) = contract.functions_declared
    tests = [n for n in function.nodes if n.type in (NodeType.IF, NodeType.IFLOOP)]
    assert [is_negated_condition(n) for n in tests] == [True, False, True]
    sources = [condition_source(n) for n in tests]
    assert [s.content if s is not None else None for s in sources] == ["!x", "x", "!(n > 3)"]
