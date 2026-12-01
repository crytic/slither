# pragma version ~=0.4.3

# A default argument can be a constant, which the interpreter reads when the argument is
# missing (Vyper test calling_convention/test_default_parameters.py::test_default_param_interface)
interface Foo:
    def bar(): payable

FOO: constant(Foo) = Foo(0xFFfFfFffFFfffFFfFFfFFFFFffFFFffffFfFFFfF)
LIMIT: constant(uint256) = 7 * 6


@external
def faz(a: uint256, b: Foo = FOO) -> Foo:
    return b


@external
def limit(a: uint256, b: uint256 = LIMIT) -> uint256:
    return a % 100 + b
