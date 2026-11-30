def test_vyper_external_calls_classification(slither_from_vyper_source):
    source = """
@internal
def foo():
    pass

@external
def test(a: address):
    self.foo()
    raw_call(a, b"")
    send(a, 1)
    x: bytes32 = keccak256(b"")
"""
    with slither_from_vyper_source(source) as sl:
        contract = sl.contracts[0]
        func = contract.get_function_from_signature("test(address)")

        external_called = [
            str(call_expr.called) for call_expr in func.external_calls_as_expressions
        ]
        assert any("raw_call" in name for name in external_called)
        # Vyper's send reverts on failure: it is lowered to Solidity's transfer
        assert any("transfer" in name for name in external_called)

        internal_calls = [
            call_expr for node in func.nodes for call_expr in node.internal_calls_as_expressions
        ]
        internal_called = [str(call_expr.called) for call_expr in internal_calls]
        assert any("self.foo" in name for name in internal_called)
        assert any("keccak256" in name for name in internal_called)
