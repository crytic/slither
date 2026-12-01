// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// Assembly can move a calldata `bytes` or dynamic array: `x.offset := o` and `x.length := n`
// make x the calldata at the new offset and length (solc semantic tests
// inlineAssembly/calldata_assign.sol and inlineAssembly/calldata_array_assign_dynamic.sol). The
// calldata stays in the calldata, which via-IR checks where the interpreter does not.
contract CalldataPartAssignment {
    function slice(bytes calldata x, uint8 offset, uint8 length)
        external
        pure
        returns (bytes memory, uint256, uint256)
    {
        uint256 start = offset % msg.data.length;
        uint256 size = length % (msg.data.length - start + 1);
        assembly {
            x.offset := start
            x.length := size
        }
        uint256 o;
        uint256 l;
        assembly {
            o := x.offset
            l := x.length
        }
        return (x, o, l);
    }

    function pairs(uint256[2][] calldata x, uint8 length)
        external
        pure
        returns (uint256[2][] memory r)
    {
        uint256 size = length % ((msg.data.length - 0x44) / 64 + 1);
        assembly {
            x.offset := 0x44
            x.length := size
        }
        r = x;
    }
}
