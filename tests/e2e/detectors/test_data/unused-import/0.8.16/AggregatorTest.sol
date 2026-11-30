// SPDX-License-Identifier: Unlicense
pragma solidity 0.8.16;

// Uses none of its imports: it gathers them for the files importing it
import "./A.sol";
import "./NamedImportInterface.sol";

library Aggregator {
    uint256 internal constant VERSION = 1;
}
