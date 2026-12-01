//@ exhaustive: stale
// SAILFISH-style reentrancy hazards at each external call (slither/analyses/reentrancy/hazards.py).

// The lock holds during the call: only deposit can be reentered, and its write to the
// balance is lost when withdraw resets it.
contract Guarded {
    uint256 private constant ENTERED = 2;
    uint256 private status = 1;
    mapping(address => uint256) balances;

    modifier nonReentrant() {
        require(status != ENTERED);
        status = ENTERED;
        _;
        status = 1;
    }

    function withdraw() external nonReentrant {
        uint256 amount = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: amount}(""); //~ stale: Guarded.balances[msg.sender] by deposit
        require(ok);
        balances[msg.sender] = 0;
    }

    function deposit() external payable {
        balances[msg.sender] += msg.value;
    }
}

// cashOut cleared credit before the call: reentering addCredit first re-enables it
contract Chained {
    mapping(address => uint256) tokens;
    mapping(address => uint256) credit;

    function cashOut() external {
        uint256 c = credit[msg.sender];
        uint256 t = tokens[msg.sender];
        if (c > 0 && t > 0) {
            credit[msg.sender] = 0;
            (bool ok, ) = msg.sender.call{value: c + t}(""); //~ stale: Chained.tokens[msg.sender] by cashOut
            require(ok);
            tokens[msg.sender] = 0;
        }
    }

    function addCredit(uint256 amount) external {
        credit[msg.sender] += amount;
    }

    function buy() external payable {
        tokens[msg.sender] += msg.value;
    }
}

// A value a callee reads from storage carries the caller's calls made before it:
// withdraw reverts unless total is unchanged since before the call, so set cannot be
// reentered, as when total is read directly.
contract CheckedThroughGetter {
    mapping(address => uint256) balances;
    uint256 total;

    function _total() internal view returns (uint256) {
        return total;
    }

    function withdraw() external {
        uint256 before = _total();
        uint256 amount = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: amount}(""); //~ !stale: CheckedThroughGetter.balances[msg.sender]
        //~| !stale: CheckedThroughGetter.total
        require(ok);
        require(_total() == before);
        balances[msg.sender] = 0;
        total = before - amount;
    }

    function set(uint256 x) external {
        total = x;
        balances[msg.sender] = x;
    }
}

// this.lock() locks the contract's own address, not the caller's: withdraw can be
// reentered by the same caller.
contract SelfCallLock {
    mapping(address => uint256) balances;
    mapping(address => bool) locked;
    address owner = address(this);

    function lock() external {
        require(msg.sender == owner);
        locked[msg.sender] = true;
    }

    function withdraw() external {
        require(!locked[msg.sender]);
        this.lock();
        uint256 amount = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: amount}(""); //~ stale: SelfCallLock.balances[msg.sender] by withdraw
        require(ok);
        balances[msg.sender] = 0;
    }
}

// cursor.length is a stored field, not the length of slots: slots[cursor.length] is not
// where push writes, so set() can overwrite it while claim() pays out.
contract Slots {
    struct Cursor { uint256 length; }
    Cursor cursor;
    uint256[] slots;

    function claim() external {
        uint256 amount = slots[cursor.length];
        (bool ok, ) = msg.sender.call{value: amount}(""); //~ stale: Slots.slots[load(Slots.cursor.length)] by set
        require(ok);
        slots[cursor.length] = 0;
    }

    function set(uint256 i, uint256 amount) external {
        slots[i] = amount;
    }
}

// A value read after the call to compute another call is stale if a reentry changes it
contract Destructive {
    mapping(address => uint256) owed;
    IPay token;

    function claim() external {
        require(owed[msg.sender] > 0);
        (bool ok, ) = msg.sender.call(""); //~ destructive: Destructive.owed[msg.sender] by setOwed
        require(ok);
        token.pay(msg.sender, owed[msg.sender]);
    }

    function setOwed(uint256 v) external { owed[msg.sender] = v; }
}

interface IPay { function pay(address to, uint256 amount) external; }
