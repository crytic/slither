// State inconsistencies the reentrancy oracle (test_reentrancy_oracle.py) finds and the
// reentrancy analysis (slither/analyses/reentrancy/hazards.py) does not report.

// pay writes trace after the call from b, read before it; take changes the balance b was
// read from (and trace): the reentrant order matches neither serial one. The write re-reads
// trace after the call, so it is classified benign.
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

// The second call sends an amount read after the first call, in another node: the read is
// not seen as feeding a call, so it is no destructive read.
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
