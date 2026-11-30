// SPDX-License-Identifier: Unlicense
pragma solidity 0.8.16;

// IDoc is only named by the @inheritdoc tag, which solc resolves in this file's scope
import {IDoc} from "./InheritdocInterface.sol";
import {DocBase} from "./InheritdocBase.sol";

contract Doc is DocBase {
    /// @inheritdoc IDoc
    function f() external pure override returns (uint256) {
        return 1;
    }
}
