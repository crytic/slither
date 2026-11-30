// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
import { Structs as FluidLiquidityResolverStructs } from "../liquidity/structs.sol";
abstract contract Structs {
    struct DexState { ShiftChanges shifts; FluidLiquidityResolverStructs.UserSupplyData supply; }
    struct ShiftChanges { uint256 y; }
}
