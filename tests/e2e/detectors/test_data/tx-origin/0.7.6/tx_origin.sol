// pragma solidity ^0.5.0;

contract TxOrigin {

    address payable owner;

    constructor() public{ owner = msg.sender; }

    function bug0() public{
        require(tx.origin == owner);
    }

    function bug2() public{
        if (tx.origin != owner) {
            revert();
        }
    }

    function legit0() public{
        require(tx.origin == msg.sender);
    }
    
    function legit1() public{
        tx.origin.transfer(address(this).balance);
    }

    function bug3() public{
        address origin = tx.origin;
        require(origin == owner);
    }

    function bug4(address relayer) public{
        require(tx.origin == owner && msg.sender == relayer);
    }

    function legit2() public{
        address sender = msg.sender;
        require(sender == tx.origin);
    }
}
