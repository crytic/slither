// SPDX-License-Identifier: Unlicense
pragma solidity 0.8.16;

import {INamed} from "./NamedImportInterface.sol";
// Unused: NamedDependency is never referenced. Its file also uses INamed, which this file
// imports itself.
import {NamedDependency} from "./NamedImportDependency.sol";

contract NamedImportUnused {
    constructor(INamed named) {}
}
