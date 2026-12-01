// State inconsistencies the reentrancy analysis (slither/analyses/reentrancy/hazards.py)
// once missed, which the reentrancy oracle (test_reentrancy_oracle.py) found.

// pay writes trace after the call from b, read before it; take changes the balance b was
// read from (and trace): the reentrant order matches neither serial one. The write re-reads
// trace after the call: only the provenance of its value makes it stale.
contract StaleDerivedWrite {
    mapping(address => uint256) bank;
    uint256 public trace;

    function deposit() public payable {
        bank[msg.sender] += msg.value;
    }

    function pay(uint256 amt) public {
        uint256 b = bank[msg.sender];
        require(b >= amt);
        (bool ok, ) = msg.sender.call("");
        require(ok);
        trace = trace * 5 + b;
    }

    function take(uint256 amt) public {
        bank[msg.sender] -= amt % (bank[msg.sender] + 1);
        trace += 1;
    }
}

// The second call sends an amount read after the first call, in another node: the load
// feeds the call through a local variable, a destructive read.
contract SeparateNodeRead {
    uint256 public total;

    function deposit() public payable {
        total += msg.value;
    }

    function pay(uint256 amt) public {
        uint256 b = total;
        if (b < amt) {
            return;
        }
        total -= amt;
        (bool ok, ) = msg.sender.call("");
        require(ok);
        uint256 again = total;
        (bool sent, ) = msg.sender.call{value: again % (address(this).balance + 1)}("");
        require(sent);
    }
}

// claim records the balance read before the call; a reentrant deposit changes the balance
// (and last): the recorded value is stale.
contract BalanceDerivedWrite {
    uint256 public last;

    function deposit() public payable {
        last += 1;
    }

    function claim() public {
        uint256 b = address(this).balance;
        (bool ok, ) = msg.sender.call("");
        require(ok);
        last = last * 3 + b;
    }
}

// pay sends ether, which leaves before the reentry point, then writes trace; a reentrant
// sweep pays from the lowered balance and writes trace first: neither serial order.
contract PendingBalance {
    uint256 public trace;

    function deposit() public payable {}

    function pay(uint256 amt) public {
        (bool ok, ) = msg.sender.call{value: amt % (address(this).balance + 1)}("");
        require(ok);
        trace = trace * 5 + 1;
    }

    function sweep() public {
        (bool ok, ) = msg.sender.call{value: address(this).balance / 2}("");
        trace += ok ? 1 : 2;
    }
}
