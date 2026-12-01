// solc 0.4.1 legacy
// test_nested_ifs_with_loop_legacy
contract NestedIfsWithLoopLegacy {
    function foo(uint a) public returns (uint x) {
        x = a;
        if(a == 1) {
            return a;
        } else {
            for (uint i = 0; i < 10; i++) {
                if (x > 10) {
                    if (a < 0) {
                        x = 10 * x;
                    } else {
                        throw;
                    }
                } else {
                    x++;
                }
            }
        }
    }
}
