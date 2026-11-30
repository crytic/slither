// crytic/slither#2838: `A.m` invokes A's modifier, not the override of the analyzed contract
contract A {
    uint256 public x;

    modifier m() virtual {
        x = 1;
        _;
    }
}

contract C is A {
    modifier m() override {
        x = 2;
        _;
    }

    function qualified() public A.m returns (uint256) {
        return x;
    }

    function unqualified() public m returns (uint256) {
        return x;
    }
}
