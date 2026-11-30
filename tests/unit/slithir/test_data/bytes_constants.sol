pragma solidity ^0.8.0;

// crytic/slither#2721: a string and a hex literal of the same text are different bytes
contract BytesConstants {
    bytes32 public constant KEY = bytes32("UmbrellaFeeds");
    bytes32 public constant TEXT = bytes32("0xaaeeaa");
    bytes32 public constant HEX = bytes32(hex"aaeeaa");
    bytes32 public constant HASH = keccak256(hex"aaeeaa");

    function use() public pure returns (bool) {
        return TEXT != HEX && HASH != KEY;
    }
}
