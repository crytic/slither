// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
// crytic/slither#2954: a contract named like the contract it imports under an alias
import { Structs } from "./dex/structs.sol";
contract FluidDexResolver is Structs {
    function shifts(DexState memory d) external pure returns (uint256) { return d.shifts.y + d.supply.supply; }
}
