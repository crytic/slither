pragma solidity 0.5.16;

// crytic/slither#2267: a modulo is weak randomness only on block values
contract ModuloSources {
    function power(uint256 x, uint256 n) internal pure returns (uint256 z) {
        assembly {
            switch mod(n, 2) case 0 { z := 1 } default { z := x }
        }
    }

    function parity(uint256 x, uint256 y) internal pure returns (uint256 z) {
        z = (x + y) % 2;
    }

    function both(uint256 x, uint256 n) external pure returns (uint256) {
        return parity(power(x, n), 1);
    }

    function lottery() external view returns (uint256) {
        return block.timestamp % 2;
    }
}
