// SAILFISH TOD false positive (PoolManager.addFee): `if (fees[a] == 0) fees[a] = fee; else
// fees[a] += fee;` sets a zero balance to fee, which adds it like +=; another user's fee
// only raises what getFee() pays. Resetter.reset() sets it to an arbitrary value
pragma solidity 0.8.28;

contract Fees {
    mapping(address => uint256) fees;

    function addFee(address a) external payable {
        if (fees[a] == 0) {
            fees[a] = msg.value;
        } else {
            fees[a] += msg.value;
        }
    }

    function getFee() external {
        payable(msg.sender).transfer(fees[msg.sender] / 2);
    }
}

contract Resetter {
    mapping(address => uint256) fees;

    function addFee(address a, uint256 value) external payable {
        if (fees[a] == 1) {
            fees[a] = value;
        } else {
            fees[a] += msg.value;
        }
    }

    function getFee() external {
        payable(msg.sender).transfer(fees[msg.sender] / 2);
    }
}
