// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;
struct ConstructorParams { address token; }
abstract contract Base {
    address public immutable TOKEN;
    constructor(ConstructorParams memory p) { TOKEN = p.token; }
}
