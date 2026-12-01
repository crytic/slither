// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// solc copies a recursive struct between storage locations directly, from the live source: a
// source that contains the target grows as it is copied, and the copy never ends (solc
// semantic tests structs/copy_recursive_struct_overlap_*). Before 0.8.39, a target that
// contains the source reads the source after overwriting it.
contract RecursiveStructStorageCopy {
    struct Node {
        Node[] children;
        uint256 balance;
    }

    Node root;

    function grow(uint8 balance) external {
        root.children.push();
        root.children[0].children.push();
        root.children[0].children[0].balance = balance;
        root.children[0].balance = uint256(balance) + 1;
    }

    function sourceContainsTarget() external {
        Node storage source = root;
        root.children[0].children[0] = source;
    }

    function targetContainsSource() external returns (uint256, uint256, uint256) {
        root = root.children[0];
        uint256 first = root.children.length > 0 ? root.children[0].balance : 7;
        return (root.balance, root.children.length, first);
    }
}
