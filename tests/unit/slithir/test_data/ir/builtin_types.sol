// The types of builtin results
contract BuiltinTypes {
    // crytic/slither#1910: blockhash returns a bytes32 in Solidity and a word in Yul
    function blockHashes() external view returns (bytes32 a, uint256 w) {
        a = blockhash(block.number - 1);
        assembly {
            w := blockhash(sub(number(), 1))
        }
    }
}

interface IAnswer {
    function answer() external returns (uint256);
}

contract TypeMembers {
    // crytic/slither#1810: type(I) does nothing at runtime once its member is a constant
    function interfaceId() external pure returns (bytes4) {
        return type(IAnswer).interfaceId;
    }

    function name() external pure returns (string memory) {
        return type(IAnswer).name;
    }

    // crytic/slither#2129: the length of the code of an address
    function codeLength() external view returns (uint256) {
        return msg.sender.code.length;
    }

    // crytic/slither#2645: in parentheses
    function parenthesizedMax() external pure returns (uint8) {
        return (type(uint8)).max;
    }
}
