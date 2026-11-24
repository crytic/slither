"""Conversion of Vyper type annotations."""

from slither.core.solidity_types.bounded_array_type import BoundedArrayType


def test_dynarray_bound_constant(slither_from_vyper_source):
    with slither_from_vyper_source(
        """
MAX: constant(uint256) = 2 + 3
xs: DynArray[uint256, MAX]
"""
    ) as sl:
        contract = sl.contracts[0]
        xs_type = contract.get_state_variable_from_name("xs").type
        assert isinstance(xs_type, BoundedArrayType)
        assert xs_type.max_length == 5
        assert str(xs_type.max_length_expression) == "MAX"
        # The bound is lowered once: one reference to the constant
        references = contract.get_state_variable_from_name("MAX").references
        assert [r.lines for r in references] == [[3]]
