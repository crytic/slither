// The value-set analysis does not fold file-level constants: a check against one is not seen
uint256 constant FILE_HALF_ORDER = 0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0;

library Checked {
    function recover(bytes32 h, uint8 v, bytes32 r, bytes32 s) internal pure returns (address) {
        if (uint256(s) > 0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0) {
            revert();
        }
        return ecrecover(h, v, r, s);
    }
}

library Unchecked {
    function recover(bytes32 h, uint8 v, bytes32 r, bytes32 s) internal pure returns (address) {
        return ecrecover(h, v, r, s);
    }
}

contract Malleable {
    // secp256k1n / 2
    uint256 constant HALF_ORDER = 0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0;

    mapping(bytes32 => bool) claimed;

    function bad_raw(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) {
        return ecrecover(h, v, r, s);
    }

    // The mask keeps s below 2^255, not below secp256k1n / 2
    function bad_vs(bytes32 h, bytes32 r, bytes32 vs) external pure returns (address) {
        bytes32 s = vs & bytes32(0x7fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff);
        uint8 v = uint8((uint256(vs) >> 255) + 27);
        return ecrecover(h, v, r, s);
    }

    function bad_uncheckedLibrary(bytes32 h, uint8 v, bytes32 r, bytes32 s) external returns (address) {
        claimed[keccak256(abi.encodePacked(r, s, v))] = true;
        return Unchecked.recover(h, v, r, s);
    }

    function bad_helperUnchecked(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) {
        return _recover(h, v, r, s);
    }

    function good_revert(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) {
        if (uint256(s) > HALF_ORDER) {
            revert();
        }
        return ecrecover(h, v, r, s);
    }

    function good_require(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) {
        require(uint256(s) <= HALF_ORDER);
        return ecrecover(h, v, r, s);
    }

    function good_returnZero(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) {
        if (uint256(s) > HALF_ORDER) {
            return address(0);
        }
        return ecrecover(h, v, r, s);
    }

    function good_checkedLibrary(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) {
        return Checked.recover(h, v, r, s);
    }

    // The caller bounds s before the helper recovers
    function good_helperChecked(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) {
        require(uint256(s) <= HALF_ORDER);
        return _recover(h, v, r, s);
    }

    // The precompile called from assembly (as solady's ECDSA does) is not ecrecover
    function good_precompile(bytes32 h, uint8 v, bytes32 r, bytes32 s) external view returns (address signer) {
        assembly {
            let m := mload(0x40)
            mstore(m, h)
            mstore(add(m, 0x20), v)
            mstore(add(m, 0x40), r)
            mstore(add(m, 0x60), s)
            pop(staticcall(gas(), 1, m, 0x80, 0x00, 0x20))
            signer := mload(0x00)
        }
    }

    // A false positive: see FILE_HALF_ORDER
    function fp_fileLevelConstant(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) {
        require(uint256(s) <= FILE_HALF_ORDER);
        return ecrecover(h, v, r, s);
    }

    function _recover(bytes32 h, uint8 v, bytes32 r, bytes32 s) internal pure returns (address) {
        return ecrecover(h, v, r, s);
    }
}
