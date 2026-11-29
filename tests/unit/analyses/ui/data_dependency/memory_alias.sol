//@ known-bug: data_dependency: a write through one name of a memory struct is not seen through another
// Memory structs and arrays are references: after t = u both names refer to the same
// memory, so a write through one is read through the other. Passing u to a memory
// parameter is handled (fields.sol).

contract MemoryAlias {
    struct S { uint x; uint y; }

    function local(uint a) public pure returns (uint r) {
        S memory u;
        S memory t = u;
        t.x = a;
        r = u.x; //~ depends: r <- a
    }

    function array(uint c) public pure returns (uint r) {
        uint[] memory u = new uint[](1);
        uint[] memory t = u;
        t[0] = c;
        r = u[0]; //~ depends: r <- c
    }
}
