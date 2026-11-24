pragma solidity ^0.8.0;

contract A {
    struct Info {
        uint256 tokenId;
        address owner;
    }

    address signerAddress;
    address immutable trusted;
    uint256 maxBreed = 5;
    mapping(uint256 => mapping(uint256 => address)) list;
    mapping(uint256 => uint256) count;
    mapping(address => uint256) nonces;
    mapping(bytes32 => bool) usedDigests;

    constructor(address t) {
        require(t != address(0));
        trusted = t;
    }

    function mint(uint256 tokenId, address addr) internal {
        require(count[tokenId] < maxBreed, "");
        list[tokenId][count[tokenId]] = addr;
        count[tokenId]++;
    }

    function _recover(bytes32 digest, uint8 v, bytes32 r, bytes32 s) internal pure returns (address) {
        return ecrecover(digest, v, r, s);
    }

    function bad_noSignerCheck_noNonce(Info calldata info, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 hash = keccak256(abi.encode(info));
        bytes32 data = keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", hash));
        address receiver = ecrecover(data, v, r, s);
        mint(info.tokenId, receiver);
    }

    function bad_noSignerCheck_withNonce(Info calldata info, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 hash = keccak256(abi.encode(info, nonces[msg.sender]++));
        bytes32 data = keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", hash));
        address receiver = ecrecover(data, v, r, s);
        mint(info.tokenId, receiver);
    }

    function bad_withRequire_noNonce(Info calldata info, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 hash = keccak256(abi.encode(info));
        bytes32 data = keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", hash));
        address receiver = ecrecover(data, v, r, s);
        require(receiver != address(0), "ECDSA: invalid signature");
        mint(info.tokenId, receiver);
    }

    function bad_withIF_noNonce(Info calldata info, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 hash = keccak256(abi.encode(info));
        bytes32 data = keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", hash));
        address receiver = ecrecover(data, v, r, s);
        if (receiver == address(0)) revert();
        mint(info.tokenId, receiver);
    }

    // the stored signer may be unset (zero), so an invalid signature passes
    function bad_compareWithState(uint256 tokenId, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 digest = keccak256(abi.encode(tokenId, nonces[msg.sender]++));
        require(ecrecover(digest, v, r, s) == signerAddress);
        mint(tokenId, msg.sender);
    }

    // the recovered address comes back through an internal wrapper
    function bad_wrapper(uint256 tokenId, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 digest = keccak256(abi.encode(tokenId, nonces[msg.sender]++));
        require(_recover(digest, v, r, s) == signerAddress);
        mint(tokenId, msg.sender);
    }

    // the comparison is with an address proven non-zero at construction
    function good_compareWithTrusted(uint256 tokenId, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 digest = keccak256(abi.encode(tokenId, nonces[msg.sender]++));
        require(trusted != address(0));
        require(ecrecover(digest, v, r, s) == trusted);
        mint(tokenId, msg.sender);
    }

    // the digest is recorded as used
    function good_usedDigest(uint256 tokenId, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 digest = keccak256(abi.encode(tokenId));
        require(!usedDigests[digest]);
        usedDigests[digest] = true;
        address signer = ecrecover(digest, v, r, s);
        require(signer != address(0) && signer == signerAddress);
        mint(tokenId, msg.sender);
    }

    // a view function cannot be replayed, but its comparison still needs the zero check
    function bad_viewCompare(bytes32 digest, uint8 v, bytes32 r, bytes32 s) external view returns (bool) {
        return ecrecover(digest, v, r, s) == signerAddress;
    }

    function good_withNonceAndSignerCheck(Info calldata info, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 data = keccak256(
            abi.encodePacked("\x19Ethereum Signed Message:\n32", keccak256(abi.encode(info, nonces[msg.sender]++)))
        );
        address receiver = ecrecover(data, v, r, s);
        require(receiver != address(0), "ECDSA: invalid signature");
        mint(info.tokenId, receiver);
    }
}
