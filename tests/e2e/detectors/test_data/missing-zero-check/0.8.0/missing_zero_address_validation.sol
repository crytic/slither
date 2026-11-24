pragma solidity ^0.8.0;

contract MissingZeroCheckDataflow {
    address owner;
    address admin;
    address payable receiver;

    modifier nonZero(address a) {
        require(a != address(0), "zero");
        _;
    }

    modifier onlyOwner() {
        require(msg.sender == owner);
        _;
    }

    function _requireNonZero(address a) internal pure {
        require(a != address(0), "zero");
    }

    function _isNonZero(address a) internal pure returns (bool) {
        return a != address(0);
    }

    function _check(address a) internal pure {
        _requireNonZero(a);
    }

    // crytic/slither#1544: comparing msg.sender with owner does not check addr
    function bad_owner_compare(address addr) public {
        require(msg.sender == owner);
        owner = addr;
    }

    // a condition that reads the variable is not a zero check
    function bad_other_compare(address newOwner) public {
        require(newOwner != owner);
        owner = newOwner;
    }

    // a disjunction does not imply the check
    function bad_disjunction(address newOwner, bool force) public {
        require(newOwner != address(0) || force);
        owner = newOwner;
    }

    // the check happens on one path only
    function bad_one_branch(address newOwner, bool flag) public {
        if (flag) {
            require(newOwner != address(0));
        }
        owner = newOwner;
    }

    // the check happens after the write
    function bad_late_check(address newOwner) public {
        owner = newOwner;
        require(newOwner != address(0));
    }

    function bad_modifier_on_other_arg(address a, address b) public nonZero(a) {
        admin = b;
    }

    function good_require(address newOwner) public onlyOwner {
        require(newOwner != address(0));
        owner = newOwner;
    }

    function good_if_revert(address newOwner) public {
        if (newOwner == address(0)) revert();
        owner = newOwner;
    }

    function good_if_guard(address newOwner) public {
        if (newOwner != address(0)) {
            owner = newOwner;
        }
    }

    function good_conjunction(address newOwner, uint256 v) public {
        require(newOwner != address(0) && v > 0);
        owner = newOwner;
    }

    function good_negation(address newOwner) public {
        require(!(newOwner == address(0)));
        owner = newOwner;
    }

    function good_modifier(address newOwner) public nonZero(newOwner) {
        owner = newOwner;
    }

    function good_helper(address newOwner) public {
        _requireNonZero(newOwner);
        owner = newOwner;
    }

    function good_nested_helper(address newOwner) public {
        _check(newOwner);
        owner = newOwner;
    }

    function good_bool_helper(address newOwner) public {
        require(_isNonZero(newOwner), "zero");
        owner = newOwner;
    }

    function good_copy(address newOwner) public {
        address candidate = newOwner;
        require(candidate != address(0));
        owner = newOwner;
    }

    function good_cast(address newOwner) public {
        require(uint160(newOwner) > 0);
        owner = newOwner;
    }

    function good_send(address payable to) public {
        require(to != address(0));
        to.transfer(address(this).balance);
    }

    function bad_send(address payable to) public {
        to.transfer(address(this).balance);
    }
}
