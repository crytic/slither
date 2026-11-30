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

    // the other side of the comparison is checked in the same condition
    function good_otherSideChecked(address from, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 d = keccak256(abi.encode(from, nonces[from]++));
        require(from == ecrecover(d, v, r, s) && from != address(0));
        admin = from;
    }

    // the nonce is read but never incremented
    function bad_nonceNotBumped(uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 d = keccak256(abi.encode(x, nonces[msg.sender]));
        address rec = ecrecover(d, v, r, s);
        require(rec != address(0) && rec == owner);
        admin = address(uint160(x));
    }
}

// ERC-3009: a signed nonce is checked and marked used by helpers
contract Authorizations {
    mapping(address => mapping(bytes32 => bool)) usedNonces;
    mapping(address => mapping(address => uint256)) allowance;

    function _consume(address authorizer, bytes32 nonce) internal {
        require(!usedNonces[authorizer][nonce]);
        usedNonces[authorizer][nonce] = true;
    }

    function _apply(address from, address to, uint256 x, bytes32 nonce) internal {
        _consume(from, nonce);
        allowance[from][to] = x;
    }

    function good_usedNonce(address from, address to, uint256 x, bytes32 nonce, uint8 v, bytes32 r, bytes32 s)
        external
    {
        bytes32 hash = keccak256(abi.encode(from, to, x, nonce));
        address rec = ecrecover(hash, v, r, s);
        require(rec != address(0) && rec == from);
        _apply(from, to, x, nonce);
    }

    // the flag is keyed by a nonce that is not signed
    function bad_unsignedNonce(address from, address to, uint256 x, bytes32 nonce, uint8 v, bytes32 r, bytes32 s)
        external
    {
        bytes32 hash = keccak256(abi.encode(from, to, x));
        address rec = ecrecover(hash, v, r, s);
        require(rec != address(0) && rec == from);
        _apply(from, to, x, nonce);
    }
}

// the nonce helper is virtual: replay protection is decided in the child that implements it
abstract contract Delegation {
    address delegatee;

    function _incrementNonce(address user) internal virtual returns (uint256);

    function good_virtualNonce(address user, address to, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 digest = keccak256(abi.encode(user, to, _incrementNonce(user)));
        address rec = ecrecover(digest, v, r, s);
        require(rec != address(0) && rec == user);
        delegatee = to;
    }
}

contract DelegationToken is Delegation {
    mapping(address => uint256) nonces;

    function _incrementNonce(address user) internal override returns (uint256) {
        return nonces[user]++;
    }
}

// keyed nonces: the signed nonce must equal a per-key counter, which is incremented
contract KeyedNonces {
    mapping(address => mapping(uint192 => uint64)) nonces;
    mapping(address => uint256) balances;
    mapping(address => uint256) counters;

    function _useCheckedNonce(address owner, uint256 keyNonce) internal {
        uint192 key = uint192(keyNonce >> 64);
        uint64 current = nonces[owner][key]++;
        if (uint64(keyNonce) != current) revert();
    }

    function good_keyedNonce(address from, uint256 x, uint256 keyNonce, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 hash = keccak256(abi.encode(from, x, keyNonce));
        address rec = ecrecover(hash, v, r, s);
        require(rec != address(0) && rec == from);
        _useCheckedNonce(from, keyNonce);
        balances[from] -= x;
    }

    // a counter is bumped but the signature does not commit to it
    function bad_counterNotSigned(address from, uint256 x, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 hash = keccak256(abi.encode(from, x));
        address rec = ecrecover(hash, v, r, s);
        require(rec != address(0) && rec == from);
        counters[from]++;
        balances[from] -= x;
    }
}

// ERC-4337: only the entry point calls, and it checks the nonce in the hash it passes
contract Account {
    address immutable entryPoint;
    address owner;
    uint256 paid;

    constructor(address ep) {
        entryPoint = ep;
        owner = msg.sender;
    }

    modifier onlyEntryPoint() {
        _checkEntryPoint();
        _;
    }

    // as OpenZeppelin's Account: msg.sender is copied before the comparison
    function _checkEntryPoint() internal view {
        address sender = msg.sender;
        require(sender == entryPoint);
    }

    function good_validateUserOp(bytes32 userOpHash, uint8 v, bytes32 r, bytes32 s, uint256 missing)
        external
        onlyEntryPoint
        returns (uint256)
    {
        address rec = ecrecover(userOpHash, v, r, s);
        paid += missing;
        return rec != address(0) && rec == owner ? 0 : 1;
    }
}
