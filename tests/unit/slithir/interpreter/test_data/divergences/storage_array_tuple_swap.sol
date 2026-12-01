// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.0;

// `(xs, ys) = (ys, xs)` on storage arrays: the right-hand components are storage pointers, not
// copies, and solc stores the components right to left (ys = xs, then xs = ys), so both arrays
// end up holding the old xs. SlithIR stored left to right through a pointer snapshot, which
// left both holding the old ys.
contract StorageArrayTupleSwap {
    uint256[] public xs;
    uint256[] public ys;

    function swap(uint8 a, uint8 b) external {
        delete xs;
        delete ys;
        xs.push(a);
        ys.push(b);
        ys.push(b);
        (xs, ys) = (ys, xs);
    }

    function lengths() external view returns (uint256, uint256) {
        return (xs.length, ys.length);
    }
}
