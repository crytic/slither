// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format, after solc's semantic tests
// abicoder/abi_encode_call_uint_bytes.sol and abi_encode_call_memory_v2.sol: the arguments of
// abi.encodeCall convert implicitly to the parameter types, which a function value gives
contract C {
    function g(bytes2, bytes2, bytes2) public {}

    function h() public {}

    function f() public view returns (bool) {
        uint16 x = 0x1234;
        bytes memory call = abi.encodeCall(this.g, (0x1234, "ab", bytes2(x)));
        bytes memory expected =
            abi.encodeWithSelector(this.g.selector, bytes2(0x1234), bytes2("ab"), bytes2(x));
        return keccak256(call) == keccak256(expected);
    }

    function empty() public view returns (bool) {
        function() external[2] memory fs;
        fs[0] = this.h;
        return keccak256(abi.encodeCall(fs[0], ())) == keccak256(abi.encodeWithSelector(this.h.selector));
    }
}
// ----
// f() -> true
// empty() -> true
