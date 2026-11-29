//@ known-bug: value_analysis: contradictory conjuncts on one variable do not prune the branch
// x > 10 and x < 5 have no common value: the meet is empty, so the branch is dead.
// Each conjunct alone refines x (refinement.sol).

contract Conjunction {
    function infeasible(uint256 x) external pure returns (uint256) {
        if (x > 10 && x < 5) {
            return x; //~ unreachable
        }
        return 0;
    }
}
