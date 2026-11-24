// crytic/slither#863: withdraw() is nonReentrant but withdrawAll() is not, so it can be reentered; Bank2 guards both
// @benchmark-solc 0.7.6
// @benchmark-class cross-function
// @benchmark-expect reentrancy-eth Bank.withdraw balances
pragma solidity 0.7.6;

interface Receiver {
    function receiveFunds() external payable;
}

abstract contract ReentrancyGuard {
    uint256 private constant _NOT_ENTERED = 1;
    uint256 private constant _ENTERED = 2;
    uint256 private _status;

    constructor() {
        _status = _NOT_ENTERED;
    }

    modifier nonReentrant() {
        _nonReentrantBefore();
        _;
        _nonReentrantAfter();
    }

    function _nonReentrantBefore() private {
        require(_status != _ENTERED, "ReentrancyGuard: reentrant call");
        _status = _ENTERED;
    }

    function _nonReentrantAfter() private {
        _status = _NOT_ENTERED;
    }
}

contract Bank is ReentrancyGuard {
    mapping(address => uint256) balances;

    function withdraw(uint256 amount) public nonReentrant {
        require(amount <= balances[msg.sender]);
        Receiver(msg.sender).receiveFunds{value: amount}();
        balances[msg.sender] -= amount;
    }

    function withdrawAll() public {
        uint256 amount = balances[msg.sender];
        balances[msg.sender] = 0;
        Receiver(msg.sender).receiveFunds{value: amount}();
    }
}

contract Bank2 is ReentrancyGuard {
    mapping(address => uint256) balances;

    function withdraw(uint256 amount) public nonReentrant {
        require(amount <= balances[msg.sender]);
        Receiver(msg.sender).receiveFunds{value: amount}();
        balances[msg.sender] -= amount;
    }

    function withdrawAll() public nonReentrant {
        uint256 amount = balances[msg.sender];
        balances[msg.sender] = 0;
        Receiver(msg.sender).receiveFunds{value: amount}();
    }
}
