// SAILFISH TOD false positives (GasCrowdsale, COE): a total only raised with SafeMath's add
// is an increment like +=; a front-runner raising it cannot lower or redirect the payment.
// Drain.pay() sends a share computed with sub, which another user's withdraw lowers
pragma solidity 0.8.28;

library SafeMath {
    function add(uint256 a, uint256 b) internal pure returns (uint256) {
        uint256 c = a + b;
        require(c >= a);
        return c;
    }

    function sub(uint256 a, uint256 b) internal pure returns (uint256) {
        require(b <= a);
        return a - b;
    }
}

contract Raise {
    using SafeMath for uint256;

    address payable beneficiary;
    uint256 raised;

    constructor() {
        beneficiary = payable(msg.sender);
    }

    receive() external payable {
        raised = raised.add(msg.value);
    }

    function payout() external {
        beneficiary.transfer(raised);
    }
}

contract Drain {
    using SafeMath for uint256;

    uint256 pot;

    function deposit() external payable {
        pot = pot.add(msg.value);
    }

    function withdraw(uint256 amount) external {
        pot = pot.sub(amount);
        payable(msg.sender).transfer(amount);
    }

    function pay() external {
        payable(msg.sender).transfer(pot);
    }
}
