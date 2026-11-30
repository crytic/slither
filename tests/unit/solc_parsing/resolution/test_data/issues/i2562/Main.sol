pragma solidity ^0.8.20;
// crytic/slither#2562: an interface named like the library of the base contract
import {VotesBase} from "./Base2.sol";
import {IVOT3, Checkpoints} from "./IVOT3.sol";
contract VOT3 is VotesBase, IVOT3 {
    Checkpoints.Checkpoint208 public last;
    function version() external pure returns (string memory) { return "1"; }
    function total() external view returns (uint256) { return _len(_total); }
}
