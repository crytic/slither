library Lib {
    function plus(uint256 a, uint256 b) internal pure returns (uint256) {
        return a + b;
    }
}

contract EvaluationOrder {
    using Lib for uint256;

    event Pair(uint256 indexed a, uint256 indexed b);

    uint256 public total;
    uint256 public other;

    function bump() internal returns (uint256) {
        total += 1;
        return 1;
    }

    function bumpOther() internal returns (uint256) {
        other += 1;
        return 1;
    }

    function getTotal() internal view returns (uint256) {
        return total;
    }

    function two(uint256 a, uint256 b) internal pure returns (uint256) {
        return a * 10 + b;
    }

    // Flagged: the result depends on the order

    function callThenRead() external returns (uint256) {
        return bump() + total;
    }

    function viewThenCall() external returns (uint256) {
        return getTotal() * bump();
    }

    function increments() external pure returns (uint256) {
        uint256 x = 3;
        return addmod(++x, ++x, x);
    }

    function indexedEvent() external {
        emit Pair(bump(), total);
    }

    function namedArguments() external returns (uint256) {
        return two({b: bump(), a: total});
    }

    function attached() external returns (uint256) {
        return bump().plus(total);
    }

    // Not flagged

    function independent() external returns (uint256) {
        return bump() + bumpOther();
    }

    function pure_(uint256 a, uint256 b) external pure returns (uint256) {
        return a * b + (a - b);
    }

    function assignment(uint256[] memory xs) public returns (uint256) {
        xs[bump() - 1] = total;
        return xs[0];
    }

    function sameOrder() external returns (uint256) {
        return two(bump(), total);
    }

    function constantOperand() external returns (uint256) {
        return bump() + 1;
    }
}

library PureMath {
    function double(uint256 a) internal pure returns (uint256) {
        return a * 2;
    }
}

interface IBalance {
    function balanceOf(address who) external view returns (uint256);
}

contract Observability {
    IBalance token;
    uint256 total;

    function twice() internal view returns (uint256) {
        return PureMath.double(total);
    }

    function held() internal view returns (uint256) {
        return token.balanceOf(address(this));
    }

    // A pure library helper and a view external call have no effect the order could change
    function viewsOnly() external view returns (uint256) {
        return twice() + held();
    }
}

// Declared in a base only: checked too
contract OrderBase {
    uint256 counter;

    function step() internal returns (uint256) {
        counter += 1;
        return counter;
    }

    function stepThenRead() external returns (uint256) {
        return step() + counter;
    }
}

contract OrderDerived is OrderBase {}
