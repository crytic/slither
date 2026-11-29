// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// In SSA form, `x_2 = delete REF` (REF into x_1) and `v_2 = delete v_1` define x_2 and v_2,
// which the interpreter left undefined (solc semantic tests array/delete/memory_arrays_delete.sol,
// variables/delete_local.sol and viaYul/delete.sol)
contract SsaDelete {
    function del(uint24 a) external pure returns (uint24[3][2] memory) {
        uint24[3][2] memory x;
        x[0][1] = a;
        delete x[1];
        return x;
    }

    function delLocal(uint256 a) external pure returns (uint256 r, uint256 v) {
        v = a;
        r = v + 1;
        delete v;
        function() internal pure returns (uint256) g = one;
        delete g;
    }

    function one() internal pure returns (uint256) {
        return 1;
    }

    function delBytes(bytes memory data) external pure returns (bytes memory) {
        delete data[0];
        return data;
    }
}
