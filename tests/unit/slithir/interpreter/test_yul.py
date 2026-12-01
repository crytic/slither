"""Assembly in the SlithIR interpreter"""

import gc
import weakref

from tests.unit.slithir.interpreter.test_interpreter import Deployed
from tests.utils import find_function

SOURCE = """
contract Y {
    function f(uint256 a) external pure returns (uint256 r) {
        assembly {
            let x := add(a, 1)
            r := x
        }
    }
}
"""


def test_yul_variables_do_not_outlive_the_compilation_unit(slither_from_solidity_source) -> None:
    """The variables Yul declares are cached per compilation unit, not for the process"""
    with slither_from_solidity_source(SOURCE, "0.8.19") as slither:
        deployed = Deployed(slither, "Y")
        assert deployed.returns("f(uint256)", ["uint256"], [1], ["uint256"]) == (2,)
        function = weakref.ref(find_function(slither, "f", "Y"))
    del deployed, slither
    gc.collect()
    assert function() is None
