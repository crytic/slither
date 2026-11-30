pragma solidity ^0.8.0;

interface IToken {
    function foo() external payable;
}

interface IProvider {
    function getPool() external view returns (address);
}

library AddressChecks {
    function check(address a) internal pure {
        require(a != address(0));
    }
}

library Lib {
    function f(address a) external pure returns (address) {
        return a;
    }
}

contract ZeroCheckSinks {
    address owner;
    address pending;
    IToken token;
    address constant ZERO = address(0);
    mapping(address => address) registry;

    modifier onlyOwner() {
        require(msg.sender == owner);
        _;
    }

    function _setOwner(address a) internal {
        owner = a;
    }

    function _setOwnerChecked(address a) internal {
        require(a != address(0));
        owner = a;
    }

    function _checked(address a) internal pure returns (address) {
        require(a != address(0));
        return a;
    }

    function _isZero(address a) internal pure returns (bool) {
        return a == address(0);
    }

    // crytic/slither#1544: a modifier comparing msg.sender is not a zero check
    function bad_issue1544(address addr) public onlyOwner {
        require(msg.sender == owner);
        owner = addr;
    }

    // the write happens in an internal function
    function bad_internal_sink(address a) public {
        _setOwner(a);
    }

    function _forward(address a) internal {
        _setOwner(a);
    }

    // reported once, here, with the store in _setOwner as the sink
    function bad_nested_helper(address a) public {
        _forward(a);
    }

    // reported once, at bad_public_setter, not again at its caller
    function bad_public_setter(address a) public {
        pending = a;
    }

    function good_calls_public_setter(address a) public {
        bad_public_setter(a);
    }

    function good_internal_sink(address a) public {
        require(a != address(0));
        _setOwner(a);
    }

    function good_checked_in_callee(address a) public {
        _setOwnerChecked(a);
    }

    // crytic/slither#1033: the stored value is returned by a checking helper
    function good_helper_return(address a) public {
        owner = _checked(a);
    }

    function good_helper_predicate(address a) public {
        if (_isZero(a)) revert();
        owner = a;
    }

    function good_early_return(address a) public {
        if (a == address(0)) return;
        owner = a;
    }

    function good_constant_zero(address a) public {
        require(a != ZERO);
        owner = a;
    }

    function good_reversed(address a) public {
        require(address(0) != a);
        owner = a;
    }

    // the parameter is a mapping key, not the stored value
    function good_key_only(address addr) public {
        owner = registry[addr];
    }

    // the stored address is a new contract
    function good_new_contract(address a) public {
        pending = address(new Child(a));
    }

    function bad_ternary(address a, bool c) public {
        owner = c ? a : msg.sender;
    }

    function bad_copy(address a) public {
        address b = a;
        pending = b;
    }

    function bad_low_level_call(address a) public {
        (bool ok, ) = a.call{value: 1}("");
        require(ok);
    }

    // crytic/slither#1043: contract-typed state variables
    function bad_token(IToken t) public {
        token = t;
    }

    function good_token(IToken t) public {
        require(t != IToken(address(0)));
        token = t;
    }

    // a high-level call to an account without code reverts
    function good_high_level_call(IToken t) public {
        t.foo();
    }

    // crytic/slither#1043: a library returning its argument is not a sink
    function good_library_return(address a) public pure returns (address) {
        return Lib.f(a);
    }

    function bad_library_result(address a) public {
        owner = Lib.f(a);
    }

    // the stored value is the result of a call on the parameter, which reverts on zero
    function good_call_result(IProvider provider) public {
        pending = provider.getPool();
    }

    // the same through a copy of the parameter, as PoolConfiguratorInstance.initialize
    function good_call_result_through_copy(IProvider provider) public {
        IProvider copy = provider;
        pending = copy.getPool();
    }

    // a library function does the check
    function good_library_check(address a) public {
        AddressChecks.check(a);
        owner = a;
    }

    function good_msg_sender() public {
        owner = msg.sender;
    }
}

contract Child {
    address parent;

    // a constructor is an entry point: p is reported
    constructor(address p) {
        parent = p;
    }
}
