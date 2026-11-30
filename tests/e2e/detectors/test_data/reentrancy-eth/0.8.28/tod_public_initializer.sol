// SAILFISH TOD (howbadlycouldthisgowrong, labelled TOD): the forwarding address is a
// constant, but set by a public misnamed initializer, so whether a deposit is forwarded or
// burned depends on whether someone called it first
pragma solidity 0.8.28;

contract Forwarder {
    address payable parent;

    function initialize() external {
        parent = payable(0x3D14410609731Ec7924ea8B1f13De544BB46A9A6);
    }

    receive() external payable {
        parent.transfer(msg.value);
    }
}
