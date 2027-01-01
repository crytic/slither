contract C{

    uint256 bad_total;
    uint256 good_total;

    function bad(uint256 depth) public {
        bad_total += 1;
        for (uint256 i = 0; i < depth; i++) {
            bad(depth - 1);
        }
    }

    function good(uint256 depth) public {
        good_total += 1;
        if (depth > 0) {
            good(depth - 1);
        }
    }
}
