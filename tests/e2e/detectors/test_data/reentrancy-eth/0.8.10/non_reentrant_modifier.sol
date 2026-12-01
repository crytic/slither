pragma solidity 0.8.10;

abstract contract Guard {
    uint256 private status = 1;

    modifier nonReentrant() {
        require(status != 2, "reentrant");
        status = 2;
        _;
        status = 1;
    }
}

// crytic/slither#735: no entry point of a contract whose entry points are all nonReentrant can
// be reentered during the call
contract GuardedVault is Guard {
    mapping(address => uint256) public balances;

    function deposit() external payable nonReentrant {
        balances[msg.sender] += msg.value;
    }

    function withdraw() external nonReentrant {
        uint256 balance = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: balance}("");
        require(ok);
        balances[msg.sender] = 0;
    }
}

contract UnguardedVault {
    mapping(address => uint256) public balances;

    function deposit() external payable {
        balances[msg.sender] += msg.value;
    }

    function withdraw() external {
        uint256 balance = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: balance}("");
        require(ok);
        balances[msg.sender] = 0;
    }
}
