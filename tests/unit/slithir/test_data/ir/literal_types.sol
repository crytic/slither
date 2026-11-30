// A number literal has the type it is converted to
contract LiteralTypes {
    event Log(int256 x);
    event Hash(bytes32 h);

    bytes32 s = 0;

    function g(bytes4 b) internal pure returns (bytes4) {
        return b;
    }

    // crytic/slither#1931: to a bytesN
    function fixedBytes() external returns (bytes32 a, bytes4 c, bytes2 d, bool e) {
        a = 0;
        bytes32 b = 0;
        c = g(0);
        d = 0x1234;
        e = b == 0;
        s = 0;
    }

    // crytic/slither#2016: to the parameter type of an event
    function events() external {
        emit Log(5);
        emit Hash(0);
    }

    // to the element type of an array literal
    function arrayLiteral() external pure returns (uint8) {
        uint8[2] memory a = [1, 2];
        return a[1];
    }

    // In Yul, a literal is a word
    function yul() external pure returns (bytes4 w) {
        assembly {
            w := 1
        }
    }
}
