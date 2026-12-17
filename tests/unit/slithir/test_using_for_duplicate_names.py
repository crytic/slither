from pathlib import Path

from slither import Slither
from slither.slithir.operations import LibraryCall

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data" / "using_for_duplicate_names"


def test_using_for_with_duplicate_type_names(solc_binary_path) -> None:
    """Two directories declare the same struct, user defined value type and global
    using-for directives (e.g. two copies of a project in one compilation). Each
    call must resolve to the library declared for its own type; picking the
    same-named copy used to return the other directory's value type and leave the
    chained call unresolved ("Impossible to generate IR")."""
    solc_path = solc_binary_path("0.8.24")
    slither = Slither(Path(TEST_DATA_DIR, "All.sol").as_posix(), solc=solc_path)

    contracts = [c for c in slither.contracts if c.name == "C"]
    assert len(contracts) == 2
    for contract in contracts:
        directory = Path(contract.source_mapping.filename.relative).parent.name
        function = contract.get_function_from_signature("f((uint256))")
        library_calls = [ir for ir in function.slithir_operations if isinstance(ir, LibraryCall)]
        assert [ir.function.name for ir in library_calls] == ["toPtr", "offset"]
        for ir in library_calls:
            assert Path(ir.function.source_mapping.filename.relative).parent.name == directory
