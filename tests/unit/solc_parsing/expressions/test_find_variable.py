from pathlib import Path

from slither import Slither
from slither.core.declarations import Function
from slither.slithir.operations import LibraryCall


TEST_DATA = Path(__file__).resolve().parent / "test_data" / "same_named_libraries"


def test_library_call_resolves_the_referenced_same_named_library(solc_binary_path) -> None:
    """crytic/slither#1622: two files declare `library ParamLibrary`; each call must reach its own"""
    slither = Slither(
        (TEST_DATA / "token" / "Token.sol").as_posix(),
        solc=solc_binary_path("0.8.15"),
        disallow_partial=True,
    )
    for contract_name, parameter_type in (("Token", "TokenParam"), ("Option", "OptionParam")):
        contract = slither.get_contract_from_name(contract_name)[0]
        calls = [
            ir
            for function in contract.functions_declared
            for ir in function.slithir_operations
            if isinstance(ir, LibraryCall)
        ]
        assert len(calls) == 1
        assert isinstance(calls[0].function, Function)
        assert str(calls[0].function.parameters[0].type) == parameter_type
