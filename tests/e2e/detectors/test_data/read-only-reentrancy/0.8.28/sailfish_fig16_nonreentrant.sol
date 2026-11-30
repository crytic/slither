// SAILFISH Fig. 16 (mutex): the lock is set during the call and every committing path
// requires it clear, so the single-function candidate is infeasible
pragma solidity 0.8.28;

interface IToken {
    function transfer(address to, uint256 amount) external;
}

contract Farm {
    bool locked;
    mapping(address => mapping(address => uint256)) work;

    modifier nonReentrant() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    function reap(address token) external nonReentrant {
        require(work[msg.sender][token] > 0);
        IToken(token).transfer(msg.sender, work[msg.sender][token]);
        work[msg.sender][token] = 0;
    }
}
