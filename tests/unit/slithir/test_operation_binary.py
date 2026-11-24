"""Binary operations of SlithIR."""

import pytest

from slither.slithir.exceptions import SlithIRError
from slither.slithir.operations import BinaryType


@pytest.mark.parametrize("operation_type", list(BinaryType))
def test_get_type_parses_each_operator(operation_type: BinaryType) -> None:
    assert BinaryType.get_type(operation_type.value) is operation_type


def test_get_type_rejects_unknown_operator() -> None:
    with pytest.raises(SlithIRError, match=r"Unknown operation type >>>$"):
        BinaryType.get_type(">>>")
