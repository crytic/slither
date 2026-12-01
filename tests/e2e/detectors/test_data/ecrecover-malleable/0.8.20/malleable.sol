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

    address signer;
    mapping(bytes32 => bool) usedSignatures;
    mapping(bytes32 => mapping(bytes32 => bool)) usedRS;
    mapping(bytes32 => bool) usedDigests;
    mapping(address => uint256) nonces;
    bytes32 lastSignature;

    // A used-set keyed by the signature: (r, n - s, v ^ 1) is a new key
    function bad_usedSignature(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 id = keccak256(abi.encodePacked(r, s, v));
        require(!usedSignatures[id]);
        usedSignatures[id] = true;
        require(ecrecover(h, v, r, s) == signer);
    }

    function bad_usedRS(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        require(!usedRS[r][s]);
        usedRS[r][s] = true;
        require(ecrecover(h, v, r, s) == signer);
    }

    function bad_storedSignature(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        require(keccak256(abi.encodePacked(r, s, v)) != lastSignature);
        lastSignature = keccak256(abi.encodePacked(r, s, v));
        require(ecrecover(h, v, r, s) == signer);
    }

    // The mask keeps s below 2^255, not below secp256k1n / 2
    function bad_vs(bytes32 h, bytes32 r, bytes32 vs) external {
        bytes32 s = vs & bytes32(0x7fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff);
        uint8 v = uint8((uint256(vs) >> 255) + 27);
        _markUsed(r, vs);
        require(ecrecover(h, v, r, s) == signer);
    }

    function bad_uncheckedLibrary(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        _markUsed(r, s);
        require(Unchecked.recover(h, v, r, s) == signer);
    }

    // A false positive: see FILE_HALF_ORDER
    function fp_fileLevelConstant(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        require(uint256(s) <= FILE_HALF_ORDER);
        _markUsed(r, s);
        require(ecrecover(h, v, r, s) == signer);
    }

    // A nonce in the digest: a second signature of the digest is replayed nowhere
    function good_noncePermit(address owner, uint256 value, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 h = keccak256(abi.encode(owner, value, nonces[owner]++));
        require(ecrecover(h, v, r, s) == owner);
    }

    function good_signerNonce(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        address recovered = ecrecover(h, v, r, s);
        require(recovered != address(0));
        nonces[recovered]++;
    }

    function good_usedDigest(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        require(!usedDigests[h]);
        usedDigests[h] = true;
        require(ecrecover(h, v, r, s) == signer);
    }

    function good_revert(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        if (uint256(s) > HALF_ORDER) {
            revert();
        }
        _markUsed(r, s);
        require(ecrecover(h, v, r, s) == signer);
    }

    function good_require(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        require(uint256(s) <= HALF_ORDER);
        _markUsed(r, s);
        require(ecrecover(h, v, r, s) == signer);
    }

    function good_checkedLibrary(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        _markUsed(r, s);
        require(Checked.recover(h, v, r, s) == signer);
    }

    // The caller bounds s before the helper recovers
    function good_helperChecked(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        require(uint256(s) <= HALF_ORDER);
        _markUsed(r, s);
        require(_recover(h, v, r, s) == signer);
    }

    // The precompile called from assembly (as solady's ECDSA does) is not ecrecover
    function good_precompile(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        _markUsed(r, s);
        address recovered;
        assembly {
            let m := mload(0x40)
            mstore(m, h)
            mstore(add(m, 0x20), v)
            mstore(add(m, 0x40), r)
            mstore(add(m, 0x60), s)
            pop(staticcall(gas(), 1, m, 0x80, 0x00, 0x20))
            recovered := mload(0x00)
        }
        require(recovered == signer);
    }

    // Malleable, but nothing identifies the signature
    function good_unkeyed(bytes32 h, uint8 v, bytes32 r, bytes32 s) external view returns (address) {
        return ecrecover(h, v, r, s);
    }

    function _markUsed(bytes32 r, bytes32 s) internal {
        bytes32 id = keccak256(abi.encodePacked(r, s));
        require(!usedSignatures[id]);
        usedSignatures[id] = true;
    }

    function _recover(bytes32 h, uint8 v, bytes32 r, bytes32 s) internal pure returns (address) {
        return ecrecover(h, v, r, s);
    }
}
