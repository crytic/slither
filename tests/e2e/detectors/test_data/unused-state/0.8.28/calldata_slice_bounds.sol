pragma solidity 0.8.28;

// crytic/slither#2291: constants read only as the bounds of calldata slices are used
contract SliceBounds {
    uint256 private constant CODE_START = 0;
    uint256 private constant CODE_END = 4;
    uint256 private constant FIRST = 4 + 32;
    uint256 private constant SECOND = 4 + 32 * 4;
    uint256 private unused;

    function split(bytes calldata data) external pure returns (bytes4 code, bytes calldata tail, bytes calldata mid) {
        tail = data[SECOND:];
        if (data.length >= CODE_END) {
            code = bytes4(data[CODE_START:CODE_END]);
        }
        mid = data[FIRST:SECOND];
    }
}
