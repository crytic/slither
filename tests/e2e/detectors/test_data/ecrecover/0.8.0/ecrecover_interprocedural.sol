pragma solidity ^0.8.0;

library SigLib {
    function check(bytes32 digest, uint8 v, bytes32 r, bytes32 s, address expected) internal pure {
        address signer = ecrecover(digest, v, r, s);
        require(signer != address(0) && signer == expected);
    }
}

contract Signatures {
    address owner;
    address immutable signer;
    address admin;
    mapping(address => uint256) nonces;
    mapping(bytes32 => bool) used;
    mapping(address => mapping(address => uint256)) allowance;
    bytes32 constant DOMAIN = keccak256("domain");

    constructor(address s) {
        owner = msg.sender;
        require(s != address(0));
        signer = s;
    }

    function setAdmin(address a) external {
        require(msg.sender == owner);
        admin = a;
    }

    function _useNonce(address o) internal returns (uint256) {
        return nonces[o]++;
    }

    function _hashTyped(bytes32 structHash) internal pure returns (bytes32) {
        return keccak256(abi.encodePacked("\x19\x01", DOMAIN, structHash));
    }

    // EIP-712: the nonce is taken by a helper and the digest built by another
    function good_permit(address o, address sp, uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 digest = _hashTyped(keccak256(abi.encode(o, sp, x, _useNonce(o))));
        address rec = ecrecover(digest, v, r, s);
        require(rec != address(0) && rec == o);
        allowance[o][sp] = x;
    }

    // an internal verifier takes the digest; its callers decide replay protection
    function _verifyAndSet(
        bytes32 d,
        uint8 v,
        bytes32 r,
        bytes32 s,
        address o,
        address sp,
        uint256 x
    ) internal {
        address rec = ecrecover(d, v, r, s);
        require(rec != address(0) && rec == o);
        allowance[o][sp] = x;
    }

    function good_callerNonce(address o, address sp, uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        _verifyAndSet(keccak256(abi.encode(o, sp, x, nonces[o]++)), v, r, s, o, sp, x);
    }

    function bad_callerNoNonce(address o, address sp, uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        _verifyAndSet(keccak256(abi.encode(o, sp, x)), v, r, s, o, sp, x);
    }

    // a library verifier, with and without a nonce at the call site
    function good_libraryNonce(uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        SigLib.check(keccak256(abi.encode(x, nonces[owner]++)), v, r, s, owner);
        admin = address(uint160(x));
    }

    function bad_libraryNoNonce(uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        SigLib.check(keccak256(abi.encode(x)), v, r, s, owner);
        admin = address(uint160(x));
    }

    // owner is set from msg.sender in the constructor and never written again
    function good_constructorOwner(uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 d = keccak256(abi.encode(x, nonces[owner]++));
        require(ecrecover(d, v, r, s) == owner);
    }

    // the immutable is checked in the constructor
    function good_checkedImmutable(uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 d = keccak256(abi.encode(x, nonces[signer]++));
        require(ecrecover(d, v, r, s) == signer);
    }

    // setAdmin may store zero, so an invalid signature can match admin
    function bad_settableAdmin(uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 d = keccak256(abi.encode(x, nonces[admin]++));
        require(ecrecover(d, v, r, s) == admin);
    }

    // the digest is marked used by a helper
    function _use(bytes32 h) internal {
        require(!used[h]);
        used[h] = true;
    }

    function good_usedViaHelper(uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 d = keccak256(abi.encode(x));
        _use(d);
        address rec = ecrecover(d, v, r, s);
        require(rec != address(0) && rec == owner);
        admin = rec;
    }

    // the nonce is read but never incremented
    function bad_nonceNotBumped(uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 d = keccak256(abi.encode(x, nonces[msg.sender]));
        address rec = ecrecover(d, v, r, s);
        require(rec != address(0) && rec == owner);
        admin = address(uint160(x));
    }
}
