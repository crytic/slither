pragma solidity 0.7.6;

// crytic/slither#778: comparing enums is not a dangerous strict equality
contract Phases {
    enum Phase { Open, Closed }

    Phase public phase;
    uint256 public deadline;

    function close() external {
        phase = Phase.Closed;
        deadline = block.timestamp;
    }

    function isOpen() external view returns (bool) {
        return phase == Phase.Open;
    }

    function isOpenAndLate() external view returns (bool) {
        return phase == Phase.Open && deadline < block.timestamp;
    }

    function full() external view returns (bool) {
        return address(this).balance == 1 ether;
    }
}
