// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;
type Ptr is uint256;
struct Order { uint256 x; }
library OrderPointers {
    function toPtr(Order memory o) internal pure returns (Ptr p) { assembly { p := o } }
}
library PtrLib {
    function offset(Ptr p, uint256 o) internal pure returns (Ptr) { return Ptr.wrap(Ptr.unwrap(p) + o); }
}
using OrderPointers for Order global;
using PtrLib for Ptr global;
