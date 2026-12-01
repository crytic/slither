// Found by the value-analysis oracle (slither/slithir/interpreter/difffuzz/value_oracle.py).

contract Loops {
    // `a > b` evaluated on abstract values compares `b < a`, not `a <= b`
    function greater() external pure returns (uint256) {
        uint256 a = 2;
        bool b = a > 1;
        if (b) {
            return a; //~ value: a == 2
        }
        return 0; //~ unreachable
    }

    // The copy `w--` makes of w in the body still holds the previous iteration's value at
    // the exit, where refining it by `w <= 0` is not a contradiction
    function countDown() external pure returns (uint256) {
        uint256 w = 1;
        while (w > 0) {
            w--;
        }
        return w; //~ value: w == 0
    }
}
