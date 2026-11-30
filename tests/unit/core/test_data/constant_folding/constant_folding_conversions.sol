contract C {
    // crytic/slither#2037: bytes4 keeps the first 4 bytes of the hash
    bytes4 constant SELECTOR = bytes4(keccak256(bytes("transfer(address,uint256)")));
    bytes32 constant SLOT = bytes32(uint256(keccak256("eip1967.proxy.implementation")) - 1);
    bytes2 constant PADDED = bytes2(bytes1(0xab));
    uint8 constant TRUNCATED = uint8(uint256(0x1234));
    int8 constant NEGATIVE = int8(uint8(0xff));
}
