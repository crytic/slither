"""The SSA form of SlithIR (node.irs_ssa and block arguments) executed by the interpreter.

The SSA interpreter must compute what the IR interpreter computes, and it reports the SSA forms
that disagree with the execution (stale versions, versions without definition).
"""

from collections.abc import Sequence

import pytest
from eth_abi.abi import encode
from eth_utils.crypto import keccak

from slither import Slither
from slither.slithir.interpreter import Interpreter, TxResult
from slither.slithir.interpreter.errors import SSAError
from slither.slithir.operations import InternalCall, Operation, PhiCallback
from slither.slithir.variables import StateIRVariable


SENDER = 0x1000000000000000000000000000000000000001
ADDRESS = 0x2000000000000000000000000000000000000002

FLOW = """
contract Flow {
    uint256 public total;
    struct S { uint256 a; }
    S one;
    S two;
    modifier twice() { total += 1; _; total += 10; }
    function loop(uint256 n) external returns (uint256 sum) {
        for (uint256 i = 0; i < n; i++) {
            uint256 fresh;
            uint256[2] memory m;
            if (i % 2 == 0) { fresh = i; }
            m[i % 2] = i + 1;
            sum += fresh + m[0] + m[1];
            if (sum > 50) break;
        }
        uint256 w = n;
        while (w > 0) { w--; total += w; }
    }
    function bump() internal returns (uint256) { total += 5; return total; }
    function reads() external twice returns (uint256) {
        uint256 before = total;
        uint256 later = bump();
        return before * 1000000 + later * 1000 + total;
    }
    function pointer(bool c, uint256 v) external returns (uint256) {
        S storage p = one;
        if (c) { p = two; }
        p.a = v;
        return one.a * 1000 + two.a;
    }
    function early(uint256 x) external returns (uint256 r) {
        r = x;
        if (x > 10) { return r * 2; }
        r += 1;
    }
}
"""


def _deploy(slither: Slither, ssa: bool) -> Interpreter:
    contract = slither.get_contract_from_name("Flow")[0]
    interpreter = Interpreter(contract.compilation_unit, ssa=ssa)
    result, _ = interpreter.deploy(contract, SENDER, ADDRESS)
    assert result.success
    return interpreter


def _call(
    interpreter: Interpreter, signature: str, types: Sequence[str], args: Sequence[object]
) -> TxResult:
    data = keccak(text=signature)[:4] + encode(list(types), list(args))
    return interpreter.transact(SENDER, ADDRESS, data)


def _is_callback_of(ir: Operation, callee: str) -> bool:
    if not isinstance(ir, PhiCallback) or not isinstance(ir.callee_ir, InternalCall):
        return False
    function = ir.callee_ir.function
    return function is not None and function.name == callee


def test_ssa_mode_reports_a_stale_state_version(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(FLOW, "0.8.19") as slither:
        reads = slither.get_contract_from_name("Flow")[0].get_function_from_signature("reads()")
        assert reads is not None
        # Read the versions from before the call to bump() after it, as if it wrote nothing
        for node in reads.nodes:
            callbacks = [ir for ir in node.irs_ssa if _is_callback_of(ir, "bump")]
            for ir in callbacks:
                assert isinstance(ir, PhiCallback) and isinstance(ir.lvalue, StateIRVariable)
                ir.lvalue.index = ir.rvalue_no_callback.index
            node.irs_ssa = [ir for ir in node.irs_ssa if ir not in callbacks]
        ssa = _deploy(slither, True)
        with pytest.raises(SSAError, match=r"total_.* holds 1 but the storage holds 6"):
            _call(ssa, "reads()", [], [])
