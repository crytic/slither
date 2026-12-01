contract Malleable {
    // secp256k1n / 2
    uint256 constant HALF_ORDER = 0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0;

    address signer;
    mapping(bytes32 => bool) usedSignatures;
    mapping(address => uint256) nonces;

    function bad_usedSignature(bytes32 h, uint8 v, bytes32 r, bytes32 s) public {
        bytes32 id = keccak256(abi.encodePacked(r, s, v));
        require(!usedSignatures[id]);
        usedSignatures[id] = true;
        require(ecrecover(h, v, r, s) == signer);
    }

    function bad_helperUnchecked(bytes32 h, uint8 v, bytes32 r, bytes32 s) public {
        _markUsed(r, s);
        require(_recover(h, v, r, s) == signer);
    }

    function good_noncePermit(address owner, uint256 value, uint8 v, bytes32 r, bytes32 s) public {
        bytes32 h = keccak256(abi.encode(owner, value, nonces[owner]++));
        require(ecrecover(h, v, r, s) == owner);
    }

    function good_require(bytes32 h, uint8 v, bytes32 r, bytes32 s) public {
        require(uint256(s) <= HALF_ORDER);
        _markUsed(r, s);
        require(ecrecover(h, v, r, s) == signer);
    }

    function good_helperChecked(bytes32 h, uint8 v, bytes32 r, bytes32 s) public {
        require(uint256(s) <= HALF_ORDER);
        _markUsed(r, s);
        require(_recover(h, v, r, s) == signer);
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
