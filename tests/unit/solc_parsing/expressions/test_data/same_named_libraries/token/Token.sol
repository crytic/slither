// SPDX-License-Identifier: MIT
pragma solidity 0.8.15;
import {Option} from "../option/Option.sol";
import {TokenParam, ParamLibrary} from "./Param.sol";
contract Token {
    Option o;
    function mint(TokenParam memory p) public { ParamLibrary.check(p);  }
}
