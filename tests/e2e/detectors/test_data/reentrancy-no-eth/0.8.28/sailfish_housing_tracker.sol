// SAILFISH Sec. VIII-B (same-function, no ether out): the listing flag is set after the
// escrow call, so a reentrant list() passes the check again and adds a second listing
pragma solidity 0.8.28;

interface IEscrow {
    function hold(address seller) external payable;
}

contract Tracker {
    mapping(address => bool) listed;
    mapping(uint256 => address) listings;
    uint256 next;

    function list(IEscrow escrow) external payable {
        require(!listed[msg.sender]);
        escrow.hold{value: msg.value}(msg.sender);
        listings[next++] = msg.sender;
        listed[msg.sender] = true;
    }
}
