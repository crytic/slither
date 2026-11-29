// SPDX-License-Identifier: MIT
pragma solidity 0.8.15;
import {OptionParam, ParamLibrary} from "./Param.sol";
contract Option {
    function mint(OptionParam memory p) public view { ParamLibrary.check(p, uint96(block.timestamp)); }
}
