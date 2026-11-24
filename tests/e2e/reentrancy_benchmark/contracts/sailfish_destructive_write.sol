// SAILFISH destructive write: nothing is written after the first call, but a reentrant setShare() changes the second payment
// @benchmark-solc 0.5.17
// @benchmark-class destructive-write
// @benchmark-expect reentrancy-eth Splitter.payout shares
// @benchmark-expect transaction-order-dependence Splitter.payout first
// @benchmark-expect transaction-order-dependence Splitter.payout second
// @benchmark-expect transaction-order-dependence Splitter.payout pots
// @benchmark-expect transaction-order-dependence Splitter.payout shares
// TOD: anyone can open an unused id, set its share or pay it out first
pragma solidity ^0.5.0;

contract Splitter {
    mapping(uint256 => uint256) shares;
    mapping(uint256 => uint256) pots;
    mapping(uint256 => address payable) first;
    mapping(uint256 => address payable) second;

    function open(uint256 id, address payable a, address payable b) public {
        require(first[id] == address(0) && second[id] == address(0));
        first[id] = a;
        second[id] = b;
    }

    function fill(uint256 id) public payable {
        pots[id] += msg.value;
    }

    function setShare(uint256 id, uint256 share) public {
        require(share <= 100);
        shares[id] = share;
    }

    function payout(uint256 id) public {
        address payable a = first[id];
        address payable b = second[id];
        uint256 pot = pots[id];
        pots[id] = 0;
        a.call.value(pot * shares[id] / 100)("");
        b.transfer(pot * (100 - shares[id]) / 100);
    }
}
