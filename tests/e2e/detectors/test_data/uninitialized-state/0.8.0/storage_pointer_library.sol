// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

library Roles {
    struct Role {
        mapping(address => bool) bearer;
    }

    function add(Role storage role, address account) internal {
        role.bearer[account] = true;
    }

    function has(Role storage role, address account) internal view returns (bool) {
        return role.bearer[account];
    }
}

contract RoleManager {
    using Roles for Roles.Role;

    // Only read through Roles.has: never initialized
    Roles.Role private _minters;
    // Written through a local storage pointer passed to Roles.add
    Roles.Role private _admins;
    // Written through Roles.add with using-for
    Roles.Role private _pausers;

    constructor() {
        Roles.Role storage admins = _admins;
        Roles.add(admins, msg.sender);
        _pausers.add(msg.sender);
    }

    function isMinter(address account) external view returns (bool) {
        return _minters.has(account);
    }

    function isAdmin(address account) external view returns (bool) {
        return _admins.has(account);
    }

    function isPauser(address account) external view returns (bool) {
        return _pausers.has(account);
    }
}
