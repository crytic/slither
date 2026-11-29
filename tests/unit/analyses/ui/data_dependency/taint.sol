// is_tainted: taint from public parameters, and from msg.* and tx.* unless only inputs count.

contract Owner {
    address owner;

    function claim() public {
        owner = msg.sender; //~ tainted(contract): owner
        //~| !tainted(contract, inputs): owner
    }
}
