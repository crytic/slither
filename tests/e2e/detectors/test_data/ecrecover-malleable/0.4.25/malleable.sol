contract Malleable {
    // secp256k1n / 2
    uint256 constant HALF_ORDER = 0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0;

    function bad_raw(bytes32 h, uint8 v, bytes32 r, bytes32 s) public pure returns (address) {
        return ecrecover(h, v, r, s);
    }

    function bad_helperUnchecked(bytes32 h, uint8 v, bytes32 r, bytes32 s) public pure returns (address) {
        return _recover(h, v, r, s);
    }

    function good_revert(bytes32 h, uint8 v, bytes32 r, bytes32 s) public pure returns (address) {
        if (uint256(s) > HALF_ORDER) {
            revert();
        }
        return ecrecover(h, v, r, s);
    }

    function good_require(bytes32 h, uint8 v, bytes32 r, bytes32 s) public pure returns (address) {
        require(uint256(s) <= HALF_ORDER);
        return ecrecover(h, v, r, s);
    }

    function good_helperChecked(bytes32 h, uint8 v, bytes32 r, bytes32 s) public pure returns (address) {
        require(uint256(s) <= HALF_ORDER);
        return _recover(h, v, r, s);
    }

    function _recover(bytes32 h, uint8 v, bytes32 r, bytes32 s) internal pure returns (address) {
        return ecrecover(h, v, r, s);
    }
}
