"""Functions slither adds to hold the initialization of state variables."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]


def test_initializer_of_derived_contract_has_every_variable(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    # Before 0.6 a derived contract can redeclare (shadow) a state variable of its base
    source = """
    contract Base { uint256 private p = 5; uint256 x = 1; uint256 y = 6; }
    contract Derived is Base { uint256 x = 2; uint256 z = 3; }
    """
    with slither_from_solidity_source(source, "0.5.17") as slither:
        derived = slither.get_contract_from_name("Derived")[0]
        initializer = derived.get_function_from_signature("slitherConstructorVariables()")
        assert initializer is not None
        written = [
            v.canonical_name for node in initializer.nodes for v in node.state_variables_written
        ]
        assert written == ["Base.p", "Base.x", "Base.y", "Derived.x", "Derived.z"]
