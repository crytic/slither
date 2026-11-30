// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: transient state variables (EIP-1153) live
// in a storage of their own, laid out like the storage, cleared at the end of each transaction,
// and reverted with the call that wrote them; tload and tstore reach it in assembly
contract C {
    uint256 transient t;
    uint128 transient a;
    uint128 transient b;
    bytes32 transient h;
    uint256 s;

    function setAndGet(uint256 v) public returns (uint256, uint256, uint128) {
        t = v;
        a = 1;
        b = 2;
        h = bytes32(v + 1);
        uint256 raw;
        assembly {
            raw := tload(a.slot)
        }
        return (t, uint256(h), uint128(raw >> 128));
    }

    function get() public view returns (uint256, uint256) {
        return (t, s);
    }

    function inner(uint256 v) public {
        t = v;
        s = v;
        require(v < 10);
    }

    function reverted() public returns (uint256, uint256) {
        t = 3;
        try this.inner(20) {} catch {}
        uint256 before = t;
        this.inner(5);
        return (before, t);
    }

    function assembly_(uint256 v) public returns (uint256 r) {
        assembly {
            tstore(7, v)
            r := add(tload(7), sload(7))
        }
    }
}
// ----
// setAndGet(uint256): 4 -> 4, 5, 2
// get() -> 0, 0
// reverted() -> 3, 5
// get() -> 0, 5
// assembly_(uint256): 6 -> 6
