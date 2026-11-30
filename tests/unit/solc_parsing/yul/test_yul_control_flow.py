"""
The CFG of inline assembly: the body of a for loop is the true branch of its condition, `break`
goes to the end of the loop, `continue` to its post block and `leave` ends the Yul function (none
of them falls through to the next statement). In assembly, `x.offset` of a state variable is a
member of it and `sload(x.slot)` a call that reads the slot.
"""

from pathlib import Path

from slither import Slither
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.slithir.operations import Member, SolidityCall

TEST_DATA = Path(__file__).resolve().parent / "test_data"


def _slither(solc_binary_path) -> Slither:
    path = (TEST_DATA / "yul_control_flow.sol").as_posix()
    return Slither(path, solc=solc_binary_path("0.8.28"), disallow_partial=True)


def _function(slither: Slither, name: str) -> Function:
    function = slither.get_contract_from_name("C")[0].get_function_from_signature(name)
    assert function is not None
    return function


def _only(nodes: list[Node], node_type: NodeType) -> Node:
    found = [node for node in nodes if node.type is node_type]
    assert len(found) == 1, found
    return found[0]


def test_loop_jumps(solc_binary_path) -> None:
    nodes = _function(_slither(solc_binary_path), "loop(uint256)").nodes
    condition = _only(nodes, NodeType.IFLOOP)
    end = _only(nodes, NodeType.ENDLOOP)
    assert condition.son_false is end
    assert condition.son_true is not None and condition.son_true.type is NodeType.IF
    assert _only(nodes, NodeType.BREAK).sons == [end]
    (post,) = _only(nodes, NodeType.CONTINUE).sons
    assert str(post.expression) == "i_loop_asm_0 = i_loop_asm_0 + 1"
    assert post.sons == [condition]


def test_leave_ends_the_yul_function(solc_binary_path) -> None:
    slither = _slither(solc_binary_path)
    yul_function = next(f for f in slither.compilation_units[0].functions if f.name == "f")
    leave = _only(yul_function.nodes, NodeType.RETURN)
    assert leave.sons == []


def test_storage_suffixes(solc_binary_path) -> None:
    function = _function(_slither(solc_binary_path), "slots()")
    irs = [ir for node in function.nodes for ir in node.irs]
    offsets = [ir for ir in irs if isinstance(ir, Member)]
    assert [(str(ir.variable_left), str(ir.variable_right)) for ir in offsets] == [("b", "offset")]
    loads = [
        ir for ir in irs if isinstance(ir, SolidityCall) and ir.function.name == "sload(uint256)"
    ]
    assert [str(ir.arguments[0]) for ir in loads] == ["b"]
