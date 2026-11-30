"""Tests for slither/core/expressions/literal.py"""

from slither.core.expressions.literal import Literal, _NUMERIC_TYPES


class TestLiteralCaching:
    """Test Literal.__str__ caching behavior."""

    def test_scientific_notation_converted(self):
        """Scientific notation should be converted."""
        lit = Literal("1e18", "uint256")
        assert str(lit) == "1000000000000000000"

    def test_numeric_types_frozenset(self):
        """Verify _NUMERIC_TYPES contains expected types."""
        assert "uint256" in _NUMERIC_TYPES
        assert "int256" in _NUMERIC_TYPES
        assert "address" in _NUMERIC_TYPES
        assert "string" not in _NUMERIC_TYPES
        assert "bytes32" not in _NUMERIC_TYPES


class TestLiteralEquality:
    """Test Literal.__eq__ behavior."""

    def test_equal_literals(self):
        """Literals with same value and subdenomination are equal."""
        lit1 = Literal("100", "uint256")
        lit2 = Literal("100", "uint256")
        assert lit1 == lit2

    def test_different_values(self):
        """Literals with different values are not equal."""
        lit1 = Literal("100", "uint256")
        lit2 = Literal("200", "uint256")
        assert lit1 != lit2

    def test_different_subdenomination(self):
        """Literals with different subdenominations are not equal."""
        lit1 = Literal("1", "uint256")
        lit2 = Literal("1", "uint256", subdenomination="ether")
        assert lit1 != lit2

    def test_not_equal_to_non_literal(self):
        """Literal should not equal non-Literal objects."""
        lit = Literal("100", "uint256")
        assert lit != "100"
        assert lit != 100
