// Declarations without value in a loop (solc >= 0.4.24): before 0.5.0 the locals of a function
// are zeroed once at its start, so the value of the previous iteration remains; from 0.5.0 each
// declaration zeroes its variable (found by generated programs on 0.4.26)
contract Declarations {
    uint256 public trace;

    function memoryArray() public returns (uint256) {
        for (uint256 i = 0; i < 3; i++) {
            uint256[3] memory za;
            za[i] = i + 1;
            trace = trace * 7 + za[0] + za[1] * 2;
        }
        return trace;
    }

    function value() public pure returns (uint256 total) {
        for (uint256 i = 0; i < 3; i++) {
            uint256 x;
            if (i == 0) {
                x = 5;
            }
            total = total * 10 + x;
        }
    }
}
