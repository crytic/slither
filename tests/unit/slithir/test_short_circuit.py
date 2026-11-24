from slither.core.cfg.node import NodeType
from slither.slithir.operations import Binary, BinaryType, Condition, Index, InternalCall


SOURCE = """
contract ShortCircuit {
    uint256[] values;
    uint256 calls;
    function bump() internal returns (bool) { calls += 1; return true; }
    function guarded(uint256 i) external view returns (bool) {
        return i < values.length && values[i] == 7;
    }
    function effect(bool c) external returns (bool) { return c || bump(); }
    function pure_operands(bool a, uint256 x, uint256 y) external pure returns (bool) {
        return a && x < y;
    }
}
"""


def _function(slither, name: str):
    return slither.get_contract_from_name("ShortCircuit")[0].get_function_from_signature(name)


def test_right_operand_is_only_evaluated_when_needed(slither_from_solidity_source) -> None:
    """`i < n && a[i] == 7` must not index `a` (and revert) when `i >= n`."""
    with slither_from_solidity_source(SOURCE) as slither:
        guarded = _function(slither, "guarded(uint256)")
        branch = next(n for n in guarded.nodes if n.type == NodeType.IF)
        assert isinstance(branch.irs[-1], Condition)
        index_nodes = [n for n in guarded.nodes if any(isinstance(ir, Index) for ir in n.irs)]
        assert index_nodes == [branch.son_true]

        effect = _function(slither, "effect(bool)")
        branch = next(n for n in effect.nodes if n.type == NodeType.IF)
        calls = [n for n in effect.nodes if any(isinstance(ir, InternalCall) for ir in n.irs)]
        assert calls == [branch.son_false]


def test_side_effect_free_operands_stay_binary(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        function = _function(slither, "pure_operands(bool,uint256,uint256)")
        assert not [n for n in function.nodes if n.type == NodeType.IF]
        assert any(
            isinstance(ir, Binary) and ir.type == BinaryType.ANDAND
            for ir in function.slithir_operations
        )
