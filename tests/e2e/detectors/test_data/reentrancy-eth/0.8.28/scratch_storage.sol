// SAILFISH TOD false positives (Dice1, LuckyDice): a slot the paying function writes before
// it reads it holds that function's value, whatever another transaction wrote first;
// Pool.claim() pays from a total others change, copied through a scratch slot
pragma solidity 0.8.28;

contract Dice {
    uint256 lucky;
    uint256 scratch;

    function roll(uint256 seed) external {
        lucky = uint256(keccak256(abi.encode(seed, block.number))) % 6;
        if (lucky < 3) {
            payable(msg.sender).transfer(1 wei);
        }
    }

    function split(uint256 amount) external {
        scratch = amount / 2;
        payable(msg.sender).transfer(scratch);
    }
}

contract Pool {
    uint256 total;
    uint256 scratch;

    function deposit() external payable {
        total += msg.value;
    }

    function drain(uint256 amount) external {
        total -= amount;
    }

    function claim() external {
        scratch = total / 10;
        payable(msg.sender).transfer(scratch);
    }
}
