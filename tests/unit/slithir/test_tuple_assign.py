from pathlib import Path

from slither import Slither
from slither.slithir.operations import Assignment
from slither.slithir.operations.unpack import Unpack
from slither.slithir.variables import ReferenceVariable, TemporaryVariable

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data" / "tuple_assign"


def test_tuple_order(solc_binary_path) -> None:
    """Test that the correct tuple components are projected when some components are left empty."""
    solc_path = solc_binary_path("0.8.15")
    slither = Slither(Path(TEST_DATA_DIR, "test_tuple_assign.sol").as_posix(), solc=solc_path)
    fn = slither.get_contract_from_name("TestEmptyComponent")[0].get_function_from_canonical_name(
        "TestEmptyComponent.test()"
    )
    unpacks = [ir for ir in fn.slithir_operations if isinstance(ir, Unpack)]
    assert unpacks[0].index == 0
    assert unpacks[1].index == 2
    assert unpacks[2].index == 3


def test_tuple_reassign(solc_binary_path) -> None:
    """Test that tuple component indexes are not reused across assignments"""
    solc_path = solc_binary_path("0.8.15")
    slither = Slither(Path(TEST_DATA_DIR, "test_tuple_assign.sol").as_posix(), solc=solc_path)
    fn = slither.get_contract_from_name("TestTupleReassign")[0].get_function_from_canonical_name(
        "TestTupleReassign.test()"
    )
    unpacks = [ir for ir in fn.slithir_operations if isinstance(ir, Unpack)]
    assert len(unpacks) == 5
    assert unpacks[3].index == 0
    assert unpacks[4].index == 1


def test_tuple_swap_reads_components_before_assigning(slither_from_solidity_source) -> None:
    """`(a, m[k]) = (m[k], a)` must not read `a` after it was overwritten."""
    source = """
    contract Swap {
        mapping(uint256 => uint256) m;
        function f(uint256 a, uint256 k) external returns (uint256) {
            (a, m[k]) = (m[k], a);
            return a;
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        function = slither.get_contract_from_name("Swap")[0].functions[0]
        assignments = [ir for ir in function.slithir_operations if isinstance(ir, Assignment)]
        to_a = next(ir for ir in assignments if str(ir.lvalue) == "a")
        to_entry = assignments[-1]
        assert isinstance(to_entry.lvalue, ReferenceVariable)
        assert isinstance(to_entry.rvalue, TemporaryVariable)
        snapshot = next(ir for ir in assignments if ir.lvalue is to_entry.rvalue)
        assert str(snapshot.rvalue) == "a"
        assert assignments.index(snapshot) < assignments.index(to_a)
