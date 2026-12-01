// solc 0.4.26
// A `using for` call on `this.balance`: the balance is a uint256, so the call binds to SafeMath.div
library SafeMath {
    function div(uint a, uint b) internal pure returns (uint) {
        return a / b;
    }
}

contract ThisBalance {
    using SafeMath for uint;

    function f(uint x) public view returns (uint) {
        return this.balance.div(x);
    }
}
