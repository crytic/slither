pragma solidity ^0.8.20;
import "./oz/Checkpoints.sol";
abstract contract VotesBase {
    using Checkpoints for Checkpoints.Trace208;
    Checkpoints.Trace208 internal _total;
    function _len(Checkpoints.Trace208 storage t) internal view returns (uint256) { return t.length(); }
}
