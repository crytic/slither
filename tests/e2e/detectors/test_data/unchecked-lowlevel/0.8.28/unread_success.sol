pragma solidity 0.8.28;

contract UnreadSuccess {
    event Failed(address dst);

    // The success flag is assigned but never read
    function bad(address payable dst) external payable {
        (bool ok, ) = dst.call{value: msg.value}("");
    }

    // The flag is read on one branch only: it is read
    function good(address payable dst, bool log) external payable {
        (bool ok, ) = dst.call{value: msg.value}("");
        if (log && !ok) {
            emit Failed(dst);
        }
    }

    // A copy of the flag is checked
    function good2(address payable dst) external payable {
        (bool ok, ) = dst.call{value: msg.value}("");
        bool copy = ok;
        require(copy);
    }

    // The flag is returned to the caller
    function good3(address payable dst) external payable returns (bool) {
        (bool ok, ) = dst.call{value: msg.value}("");
        return ok;
    }

    // Only the returned data is kept: the flag is discarded on purpose
    function good4(address payable dst) external payable returns (bytes memory data) {
        (, data) = dst.call{value: msg.value}("");
    }
}
