// Fixed-size arrays whose element size does not divide 32 bytes, and single-member enums.
contract StorageLayoutArrays {
    enum Single { Only }
    struct WithArray {
        uint8 a;
        address[3] holders;
        uint8 b;
    }

    address[3] addresses;
    uint256 afterAddresses;
    uint24[21] packedTriples;
    uint8 afterTriples;
    bytes12[5] twelves;
    Single single;
    Single single2;
    uint8 afterEnums;
    WithArray withArray;
    uint256 afterStruct;
    WithArray[2] structs;
    uint256 last;
}
