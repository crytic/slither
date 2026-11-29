==== Source: a.sol ====
// Plain imports are transitive and may be cyclic
import "b.sol";
contract A { function f(B b, C c) external {} uint constant X = Y + 1; }
uint constant Z = 3;
==== Source: b.sol ====
import "a.sol";
import "c.sol";
contract B { function g(A a) external {} }
uint constant Y = Z + 2;
==== Source: c.sol ====
import { A as AA } from "a.sol";
contract C { function h(AA a) external {} }
