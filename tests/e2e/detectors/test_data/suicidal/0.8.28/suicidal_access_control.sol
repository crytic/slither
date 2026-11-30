abstract contract Context {
    function _msgSender() internal view virtual returns (address) {
        return msg.sender;
    }
}

contract Guarded is Context {
    address owner;
    address immutable admin;
    address constant RECOVERY = address(0x1234);

    constructor() {
        owner = msg.sender;
        admin = msg.sender;
    }

    function _checkOwner() internal view {
        require(_msgSender() == owner, "not owner");
    }

    // Protected through the return of _msgSender().
    function viaContext() external {
        require(_msgSender() == owner);
        selfdestruct(payable(msg.sender));
    }

    // Protected by a check in an internal call.
    function viaInternalCheck() external {
        _checkOwner();
        selfdestruct(payable(msg.sender));
    }

    // Protected by an immutable and a constant address.
    function viaImmutable() external {
        require(msg.sender == admin || msg.sender == RECOVERY);
        selfdestruct(payable(msg.sender));
    }

    // Reported: any caller may pass open = true.
    function orOpen(bool open) external {
        require(msg.sender == owner || open);
        selfdestruct(payable(msg.sender));
    }

    // Reported: msg.sender is only hashed, not checked.
    function hashesSender(bytes32 salt) external {
        _record(keccak256(abi.encode(msg.sender, salt)));
        selfdestruct(payable(msg.sender));
    }

    function _record(bytes32) internal pure {}
}
