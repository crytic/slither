==== Source: a/Token.sol ====
contract Token { function a() external {} }
==== Source: b/Token.sol ====
contract Token { function b() external {} }
==== Source: a/User.sol ====
// Same-named contracts in different files (crytic/slither#1622)
import "./Token.sol";
contract UserA { function f(Token t) external { t.a(); new Token(); } }
==== Source: b/User.sol ====
import "./Token.sol";
import "../a/User.sol" as A;
contract UserB is A.UserA { function g(Token t) external { t.b(); Token(address(t)).b(); } }
