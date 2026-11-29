// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// In SSA form, `x_2 = delete REF` (REF into x_1) defines x_2, which the interpreter left
// undefined (solc semantic tests array/delete/memory_arrays_delete.sol and
// memory_bytes_delete_element.sol)
contract SsaDelete {
    function del(uint24 a) external pure returns (uint24[3][2] memory) {
        uint24[3][2] memory x;
        x[0][1] = a;
        delete x[1];
        return x;
    }

    function delBytes(bytes memory data) external pure returns (bytes memory) {
        delete data[0];
        return data;
    }
}
