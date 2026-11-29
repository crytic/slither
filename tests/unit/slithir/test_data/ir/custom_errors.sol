// solc 0.8.28
// test_require_error_operand_does_not_revert: the error of require(bool, error) is a value
// (slithir.error_value), revert E() reverts (slithir.revert_error)
contract CustomErrors {
    error TooSmall(uint256 value);
    uint256 total;
    function add(uint256 value) external {
        require(value > 3, TooSmall(value));
        total += value;
    }
    function fail(uint256 value) external pure {
        revert TooSmall(value);
    }
}
