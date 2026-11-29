// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: calls, values, reverts and events
contract C {
    event Stored(address indexed by, uint256 value, string note);
    error TooLarge(uint256 limit);

    uint256 public stored;
    bytes32 public tag;

    constructor(uint256 initial) payable {
        stored = initial;
    }

    function store(uint256 value) external returns (uint256 previous) {
        if (value > 1000) revert TooLarge(1000);
        previous = stored;
        stored = value;
        emit Stored(msg.sender, value, "ok");
    }

    function sub(uint8 a, uint8 b) external pure returns (uint8) {
        return a - b;
    }

    function setTag(bytes32 t) external returns (bytes32, bool) {
        tag = t;
        return (t, t == bytes32(0));
    }

    function echo(bytes calldata data) external pure returns (bytes memory, uint256) {
        return (data, data.length);
    }

    function balance() external view returns (uint256) {
        return address(this).balance;
    }

    fallback() external {
        stored = msg.data.length;
    }
}
// ----
// constructor(), 3 wei: 7 ->
// stored() -> 7
// balance() -> 3
// store(uint256): 9 -> 7
// ~ emit Stored(address,uint256,string): #0x1212121212121212121212121212120000000012, 9, 0x40, 2, "ok"
// store(uint256): 1001 -> FAILURE, hex"1f4d5abe", 1000
// sub(uint8,uint8): 3, 4 -> FAILURE, hex"4e487b71", 0x11
// sub(uint8,uint8): 4, 3 -> 1
// setTag(bytes32): left(0x4200ef) -> left(0x4200ef), false
// echo(bytes): 0x20, 3, "abc" -> 0x40, 3, 3, "abc"
// (): hex"00ff" ->
// stored() -> 2
