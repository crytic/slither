// SPDX-License-Identifier: Unlicense
pragma solidity 0.8.16;

import {INamed} from "./NamedImportInterface.sol";

contract NamedDependency {
    constructor(INamed named) {}
}
