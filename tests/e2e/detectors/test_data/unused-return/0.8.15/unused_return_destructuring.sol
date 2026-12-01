contract Data {
    function data() public pure returns (uint256, uint256) {
        return (1, 2);
    }
}

contract Destructuring {
    Data public constant DATA = Data(address(1));

    // The omitted second element is an explicit discard.
    function first() public view returns (uint256 out) {
        (out, ) = DATA.data();
    }

    // The omitted first element is an explicit discard.
    function second() public view returns (uint256) {
        (, uint256 out) = DATA.data();
        return out;
    }

    // Reported: the whole result is ignored.
    function ignored() public view {
        DATA.data();
    }
}
