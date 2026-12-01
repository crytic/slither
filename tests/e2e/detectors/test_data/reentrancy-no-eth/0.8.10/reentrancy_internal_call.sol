contract T1 {
    uint x;

    // Should be detected: x is read here, and written after the call made by re2 (#2544)
    function re() external {
        require(x != 9);
        re2();
    }

    function re2() internal {
        (bool ok, ) = address(1).call("");
        ok;
        x = 9;
    }

    // Should not be detected: the callee writes before its call
    function cei() external {
        require(x != 9);
        writeThenCall();
    }

    function writeThenCall() internal {
        x = 9;
        (bool ok, ) = address(1).call("");
        ok;
    }

    // Should not be detected: x is not read before the call
    function blind() external {
        re2();
    }
}
