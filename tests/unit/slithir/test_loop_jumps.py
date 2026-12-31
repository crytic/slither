import pytest

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function


def _jump_target(function: Function, jump_type: NodeType) -> Node:
    jumps = [n for n in function.nodes if n.type is jump_type]
    assert len(jumps) == 1
    assert len(jumps[0].sons) == 1
    assert jumps[0] in jumps[0].sons[0].fathers
    return jumps[0].sons[0]


@pytest.mark.parametrize("legacy", [True, False])
@pytest.mark.parametrize(
    "loop, target",
    [
        ("while (n > 2) { if (n == 5) { continue; } a = 1; }", "n > 2"),
        ("do { if (n == 5) { continue; } a = 1; } while (n > 2);", "n > 2"),
        ("for (; n > 2;) { if (n == 5) { continue; } a = 1; }", "n > 2"),
        ("for (; n > 2; n++) { if (n == 5) { continue; } a = 1; }", "n ++"),
        ("for (;; n++) { if (n == 5) { continue; } a = 1; }", "n ++"),
        ("while (n > 2) { for (; a > 3;) { a = 2; } if (n == 5) { continue; } a = 1; }", "n > 2"),
    ],
)
def test_continue_target(slither_from_solidity_source, loop, target, legacy) -> None:
    source = f"contract C {{ uint a; function f(uint n) public {{ {loop} }} }}"
    with slither_from_solidity_source(source, solc_version="0.8.0", legacy=legacy) as slither:
        function = slither.contracts[0].get_function_from_signature("f(uint256)")
        assert str(_jump_target(function, NodeType.CONTINUE).expression) == target


@pytest.mark.parametrize("legacy", [True, False])
@pytest.mark.parametrize(
    "loop",
    [
        "for (;;) { if (n == 1) { break; } } a = 1;",
        "while (n > 2) { for (;;) { if (n == 1) { break; } } a = 1; }",
        "for (;;) { if (n == 1) { break; } while (n > 2) { n--; } } a = 1;",
    ],
)
def test_break_target(slither_from_solidity_source, loop, legacy) -> None:
    source = f"contract C {{ uint a; function f(uint n) public {{ {loop} }} }}"
    with slither_from_solidity_source(source, solc_version="0.8.0", legacy=legacy) as slither:
        function = slither.contracts[0].get_function_from_signature("f(uint256)")
        end_loop = _jump_target(function, NodeType.BREAK)
        assert end_loop.type is NodeType.ENDLOOP
        assert [str(son.expression) for son in end_loop.sons] == ["a = 1"]
        assert all(node.is_reachable for node in function.nodes)


def test_unreachable_continue_is_parsed(slither_from_solidity_source) -> None:
    source = """
    contract C {
        uint a;
        function f(uint n) public {
            while (n > 3) {
                if (n == 4) { break; } else { break; }
                continue;
            }
        }
        function g() public { a = 1; }
    }
    """
    with slither_from_solidity_source(source, solc_version="0.8.0") as slither:
        assert slither.contracts[0].get_function_from_signature("g()").nodes
