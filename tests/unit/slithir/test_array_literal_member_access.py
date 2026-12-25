"""
Regression tests for member access on array literals, e.g. [x, x, x].first()
with a using-for binding.

Two bugs combined to crash IR generation on this pattern:
- _post_member_access never materialized the literal into a temporary array
  (unlike _post_index_access, which handles [0,1][x]), so the raw python list
  reached the Member operation and failed its rvalue assertion.
- Once materialized, InitArray propagation builds ArrayType with an int length
  while the parser builds Literal(str) lengths. Literal.__eq__ compares raw
  values, so the two ArrayType instances were unequal despite equal hashes,
  and the using_for lookup missed -> the call target resolved to None.
"""

from pathlib import Path

from slither import Slither
from slither.core.declarations.contract import Contract
from slither.core.expressions.literal import Literal
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.slithir.operations import InitArray, LibraryCall

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"


def test_int_length_normalized_to_str() -> None:
    """ArrayType(int) must equal the parser-built ArrayType(Literal(str))."""
    uint256 = ElementaryType("uint256")
    from_int = ArrayType(uint256, 3)
    from_parser = ArrayType(uint256, Literal("3", ElementaryType("uint256")))
    assert from_int == from_parser
    assert hash(from_int) == hash(from_parser)


def test_int_valued_literal_length_normalized() -> None:
    """ArrayType(Literal(int)) must equal the parser-built form as well.

    type_parsing._find_from_type_name passes Literal(depth, ...) with depth an
    int, and ConstantFolding can produce int-valued Literals; both must
    normalize to the parser convention.
    """
    uint256 = ElementaryType("uint256")
    from_int_literal = ArrayType(uint256, Literal(3, ElementaryType("uint256")))
    from_parser = ArrayType(uint256, Literal("3", ElementaryType("uint256")))
    assert from_int_literal == from_parser
    assert hash(from_int_literal) == hash(from_parser)


def test_literal_receiver_library_call(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.24")
    slither = Slither(
        Path(TEST_DATA_DIR, "array_literal_member_access.sol").as_posix(), solc=solc_path
    )

    contract = slither.get_contract_from_name("C")[0]
    function = contract.get_function_from_signature("literal_receiver(uint256)")
    assert function is not None
    operations = function.slithir_operations

    init_arrays = [ir for ir in operations if isinstance(ir, InitArray)]
    assert len(init_arrays) == 1
    assert str(init_arrays[0].lvalue.type) == "uint256[3]"

    library_calls = [ir for ir in operations if isinstance(ir, LibraryCall)]
    assert len(library_calls) == 1
    call = library_calls[0]
    assert isinstance(call.destination, Contract)
    assert call.destination.name == "Lib"
    assert call.function_name == "first"
    assert len(call.arguments) == 1
    # The argument is the materialized temporary array, not a raw literal list
    assert call.arguments[0] == init_arrays[0].lvalue


def test_variable_receiver_library_call(solc_binary_path) -> None:
    """The pre-existing variable-receiver path must keep working unchanged."""
    solc_path = solc_binary_path("0.8.24")
    slither = Slither(
        Path(TEST_DATA_DIR, "array_literal_member_access.sol").as_posix(), solc=solc_path
    )

    contract = slither.get_contract_from_name("C")[0]
    function = contract.get_function_from_signature("variable_receiver(uint256)")
    assert function is not None

    library_calls = [ir for ir in function.slithir_operations if isinstance(ir, LibraryCall)]
    assert len(library_calls) == 1
    assert library_calls[0].function_name == "first"
