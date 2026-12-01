==== Source: inner.sol ====
uint constant LIMIT = 7;
enum Mode { Off, On }
type Price is uint;
event Moved(uint amount);
struct Point { uint x; }
library Math {
    function double(uint a) internal pure returns (uint) { return 2 * a; }
}
==== Source: outer.sol ====
import "inner.sol" as In;
abstract contract Base {
    function hook() internal virtual returns (uint);
}
error Denied(uint code);
==== Source: main.sol ====
// Every name below is qualified by a module alias, possibly through another alias
import "outer.sol" as Out;
import * as In from "inner.sol";
contract Main is Out.Base {
    using In.Math for uint;
    Out.In.Point public origin;
    In.Mode public mode = In.Mode.On;
    function hook() internal pure override returns (uint) {
        return Out.In.LIMIT;
    }
    function run(uint amount) external returns (uint) {
        if (amount > In.LIMIT) revert Out.Denied(amount);
        Out.In.Point memory p = Out.In.Point(amount.double());
        In.Price price = In.Price.wrap(Out.In.Math.double(p.x));
        emit Out.In.Moved(In.Price.unwrap(price));
        return hook() + bytes(type(Out.Base).name).length;
    }
}
