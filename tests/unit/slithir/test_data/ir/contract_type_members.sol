// The types and errors declared in a contract, named through it: `A.S` is the structure S
library A {
    struct S {
        int256 x;
    }

    enum E {
        Zero,
        One
    }

    type Amount is uint256;

    error Err(uint256 code);
}

contract ContractTypeMembers {
    struct T {
        bytes payload;
    }

    // crytic/slither#1966: abi.decode into a structure of a library
    function decodeStruct(T calldata t) external pure returns (int256) {
        return abi.decode(t.payload, (A.S)).x + 3;
    }

    function construct(int256 v) external pure returns (int256) {
        A.S memory s = A.S(v);
        return s.x;
    }

    function enumMember() external pure returns (A.E) {
        return A.E.One;
    }

    function wrap(uint256 v) external pure returns (A.Amount) {
        return A.Amount.wrap(v);
    }

    function errorSelector() external pure returns (bytes4) {
        return A.Err.selector;
    }

    function revertWith(uint256 code) external pure {
        revert A.Err(code);
    }
}
