// solc semanticTests structs/copy_recursive_struct_overlap_source_contains_target_initializer:
// the storage reference an initializer's call returns has no points-to set.
contract C {
    struct Node {
        Node[] children;
        uint256[] values;
    }

    Node root = grow();

    function grow() internal returns (Node storage) {
        root.children.push();
        root.children[0].values.push(111);
        return root.children[0];
    }

    function count() external view returns (uint256) {
        return root.values.length;
    }
}
