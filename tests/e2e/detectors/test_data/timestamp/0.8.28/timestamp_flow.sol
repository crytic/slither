pragma solidity 0.8.28;
contract T {
    uint256 deadline;
    function _now() internal view returns (uint256) { return block.timestamp; }
    function _later(uint256 d) internal view returns (uint256) {
        uint256 n = _now();
        return n + d;
    }
    function set(uint256 d) external { deadline = _later(d); }
    function expired() external view returns (bool) {
        uint256 limit = deadline;
        return limit < 100;
    }
    function direct() external view returns (bool) {
        uint256 t = _later(5);
        return t > 7;
    }
}
