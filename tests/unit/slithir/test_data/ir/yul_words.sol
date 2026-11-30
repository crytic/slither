// In Yul every value is a word (crytic/slither#543): arithmetic on the address of an array is a
// uint256, not an array
contract YulWords {
    function sum(uint256[] memory data) public pure returns (uint256 first, uint256 mask) {
        assembly {
            let start := add(data, 0x20)
            first := mload(start)
            mask := not(data)
        }
    }
}

library Library {
    function g() external {}
}

// crytic/slither#582: a library name in Yul is the address of the library
contract YulLibraryAddress {
    function f() public pure returns (uint256 y) {
        assembly {
            y := Library
        }
    }
}
