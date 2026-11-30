contract Deployer {
    address owner;

    constructor() {
        owner = msg.sender;
    }

    // Passing msg.sender to a call does not restrict the caller.
    function _guard(bytes32 salt) internal view returns (bytes32) {
        return _hash(msg.sender, salt);
    }

    function _hash(address sender, bytes32 salt) internal pure returns (bytes32) {
        return keccak256(abi.encode(sender, salt));
    }

    // Reported: anyone chooses refund and receives the balance.
    function refundAll(bytes32 salt, address refund) external {
        _guard(salt);
        (bool ok, ) = refund.call{value: address(this).balance}("");
        require(ok);
    }

    // Protected: only the owner completes it.
    function sweep(address to) external {
        require(msg.sender == owner);
        (bool ok, ) = to.call{value: address(this).balance}("");
        require(ok);
    }
}
