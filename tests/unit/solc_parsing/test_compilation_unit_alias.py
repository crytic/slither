import pytest

from slither.solc_parsing import slither_compilation_unit_solc
from slither.solc_parsing.slither_compilation_unit_solc import SolidityCompilationUnit


def test_deprecated_name_is_an_alias() -> None:
    with pytest.warns(DeprecationWarning, match="SolidityCompilationUnit"):
        from slither.solc_parsing.slither_compilation_unit_solc import (
            SlitherCompilationUnitSolc,
        )
    assert SlitherCompilationUnitSolc is SolidityCompilationUnit


def test_unknown_attribute_still_raises() -> None:
    with pytest.raises(AttributeError):
        _ = slither_compilation_unit_solc.NotAClass
