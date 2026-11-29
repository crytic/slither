//@ exhaustive: stale
// Which calls can reenter, and which reentries a guard rules out. `!stale` lines pin
// past false positives; `stale` lines past false negatives.

interface IView { function peek() external view returns (uint256); }
interface IHook { function hook() external; }

library ViewLib {
    function decimals(address token) internal view {
        (bool success, ) = token.staticcall(abi.encodeWithSignature("decimals()"));
        require(success);
    }
}

// crytic/slither#126: a view function is called with STATICCALL, which cannot write
contract ViewCall {
    uint256 x;
    IView v;

    function f() external {
        uint256 before = x;
        v.peek(); //~ !stale: ViewCall.x
        x = before + 1;
    }

    // crytic/slither#1062
    function g(address token) external {
        uint256 before = x;
        ViewLib.decimals(token); //~ !stale: ViewCall.x
        x = before + 1;
    }

    function set(uint256 y) external { x = y; }
}

// crytic/slither#127: this.b() runs the contract's own code
contract SelfCall {
    uint256 x;

    function a() external {
        uint256 before = x;
        this.b(); //~ !stale: SelfCall.x
        x = before + 1;
    }

    function b() external {}
    function set(uint256 y) external { x = y; }
}

// crytic/slither#863: an internal function called only under a lock
contract InternalUnderLock {
    bool locked;
    uint256 x;
    IHook hook;

    modifier nonReentrant() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    function doSomething() internal {
        uint256 before = x;
        hook.hook(); //~ !stale: InternalUnderLock.x
        x = before + 1;
    }

    function run() external nonReentrant { doSomething(); }
    function set(uint256 y) external nonReentrant { x = y; }
}

// crytic/slither#887: the contract has no code while its constructor runs
contract InConstructor {
    uint256 x;

    constructor(IHook hook) {
        uint256 before = x;
        hook.hook(); //~ !stale: InConstructor.x
        x = before + 1;
    }

    function set(uint256 y) external { x = y; }
}

// crytic/slither#2544: the call and the write are in a callee, the read in the caller
contract Interprocedural {
    uint256 x;

    function re() external {
        require(x != 9);
        re2();
    }

    function re2() internal {
        (bool ok, ) = address(1).call(""); //~ stale: Interprocedural.x by re
        ok;
        x = 9;
    }
}

// transfer forwards 2300 gas, too little to reenter a state-changing function
contract GasStipend {
    mapping(address => uint256) balances;

    function withdraw() external {
        uint256 amount = balances[msg.sender];
        payable(msg.sender).transfer(amount); //~ !stale: GasStipend.balances[msg.sender]
        balances[msg.sender] = 0;
    }

    function deposit() external payable { balances[msg.sender] += msg.value; }
}

// Checks-effects-interactions: nothing is written after the call
contract EffectsFirst {
    mapping(address => uint256) balances;

    function withdraw() external {
        uint256 amount = balances[msg.sender];
        balances[msg.sender] = 0;
        (bool ok, ) = msg.sender.call{value: amount}(""); //~ !stale: EffectsFirst.balances[msg.sender]
        require(ok);
    }

    function deposit() external payable { balances[msg.sender] += msg.value; }
}

// A lock in transient storage is proven like one in storage
contract TransientLock {
    bool transient locked;
    mapping(address => uint256) balances;

    function withdraw() external {
        require(!locked);
        locked = true;
        uint256 amount = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: amount}(""); //~ !stale: TransientLock.balances[msg.sender]
        require(ok);
        balances[msg.sender] = 0;
        locked = false;
    }

    function deposit() external payable {
        require(!locked);
        balances[msg.sender] += msg.value;
    }
}

// OpenZeppelin 5's guard, through internal functions and constants, recognized by analysis
contract GuardThroughHelpers {
    uint256 private constant NOT_ENTERED = 1;
    uint256 private constant ENTERED = 2;
    uint256 private _status = NOT_ENTERED;
    mapping(address => uint256) balances;

    modifier nonReentrant() {
        _nonReentrantBefore();
        _;
        _nonReentrantAfter();
    }

    function _nonReentrantBefore() private {
        require(_status != ENTERED);
        _status = ENTERED;
    }

    function _nonReentrantAfter() private {
        _status = NOT_ENTERED;
    }

    function withdraw() external nonReentrant {
        uint256 amount = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: amount}(""); //~ !stale: GuardThroughHelpers.balances[msg.sender]
        require(ok);
        balances[msg.sender] = 0;
    }

    function deposit() external payable nonReentrant { balances[msg.sender] += msg.value; }
}

// The attacker is not the owner: setFee cannot be reentered, but pay can
contract OwnerOnly {
    address owner;
    uint256 fee;

    function pay(address to) external {
        uint256 amount = fee;
        (bool ok, ) = to.call{value: amount}(""); //~ stale: OwnerOnly.fee by pay
        //~| !stale: OwnerOnly.fee by setFee
        require(ok);
        fee = 0;
    }

    function setFee(uint256 f) external {
        require(msg.sender == owner);
        fee = f;
    }
}

// Read-only reentrancy: the lock keeps withdraw from being reentered, but a view
// function still observes the pending write (the Curve pool pattern)
contract ReadOnly {
    bool locked;
    uint256 totalSupply;
    uint256 reserve;

    function withdraw(uint256 amount) external {
        require(!locked);
        locked = true;
        uint256 supply = totalSupply;
        (bool ok, ) = msg.sender.call{value: amount}(""); //~ read-only: ReadOnly.totalSupply by price
        //~| !stale: ReadOnly.totalSupply
        require(ok);
        totalSupply = supply - amount;
        locked = false;
    }

    function price() external view returns (uint256) { return reserve / totalSupply; }
}
