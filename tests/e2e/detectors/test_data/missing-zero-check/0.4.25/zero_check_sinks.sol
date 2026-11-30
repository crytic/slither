pragma solidity ^0.4.25;

interface IToken {
    function foo() external payable;
}

contract ZeroCheckSinks {
    address owner;
    IToken token;
    address constant ZERO = address(0);

    modifier checkToken(IToken t) {
        if (t != IToken(address(0))) {
            _;
        }
    }

    function _setOwner(address a) internal {
        owner = a;
    }

    // crytic/slither#1544
    function bad_issue1544(address addr) public {
        require(msg.sender == owner);
        owner = addr;
    }

    function bad_internal_sink(address a) public {
        _setOwner(a);
    }

    function good_constant_zero(address a) public {
        require(a != ZERO);
        owner = a;
    }

    // crytic/slither#1043
    function bad_token(IToken t) public {
        token = t;
    }

    function good_token_modifier(IToken t) public checkToken(t) {
        token = t;
    }

    function bad_call(address a) public {
        require(a.call.value(1)(""));
    }
}
