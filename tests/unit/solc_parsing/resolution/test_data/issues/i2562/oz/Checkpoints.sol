pragma solidity ^0.8.20;
library Checkpoints {
    struct Trace208 { Checkpoint208[] _checkpoints; }
    struct Checkpoint208 { uint48 _key; uint208 _value; }
    function length(Trace208 storage self) internal view returns (uint256) { return self._checkpoints.length; }
}
