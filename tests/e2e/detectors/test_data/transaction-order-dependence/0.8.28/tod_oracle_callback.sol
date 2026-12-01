// SAILFISH TOD false positives (E93, KrakenPriceTicker): only the oracle's callback address
// writes the result, and that address is what the fixed oracle returns, so no other user
// front-runs the payout; OpenResult lets anyone write it
pragma solidity 0.8.28;

interface IOracle {
    function cbAddress() external returns (address);
}

contract Oracled {
    IOracle oracle;
    uint256 winner;

    modifier oracleAPI() {
        oracle = IOracle(0x6f28B146804dBa2D6f944C03528A8FDbc673df2C);
        _;
    }

    function callback(uint256 result) external oracleAPI {
        require(msg.sender == oracle.cbAddress());
        winner = result;
    }

    function payout() external {
        payable(address(uint160(winner))).transfer(1 ether);
    }
}

contract OpenResult {
    uint256 winner;

    function callback(uint256 result) external {
        winner = result;
    }

    function payout() external {
        payable(address(uint160(winner))).transfer(1 ether);
    }
}
