contract C {
    struct S {
        uint256 x;
        uint256 y;
    }

    struct T {
        S inner;
        uint256 z;
    }

    // crytic/slither#365: writing a field initializes the memory struct
    function issue365() external pure returns (address) {
        S memory s;
        s.x = 1;
    }

    function nested() external pure returns (uint256) {
        T memory t;
        t.inner.y = 2;
        return t.inner.y;
    }

    function fixedArray() external pure returns (uint256) {
        uint256[3] memory a;
        a[1] = 4;
        return a[1];
    }

    function readField() external pure returns (uint256) {
        S memory r;
        return r.x;
    }

    function uninitializedAddress() external {
        address payable to;
        to.transfer(1);
    }
}
