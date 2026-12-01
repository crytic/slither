"""keccak256 of a string or hex literal is a bytes32 constant that keeps the call as its origin
(crytic/slither#1512)"""

from collections.abc import Sequence

from Crypto.Hash import keccak

from slither.core.declarations import Function
from slither.core.solidity_types import ElementaryType
from slither.slithir.operations import Operation, SolidityCall
from slither.slithir.text import build_compilation_unit, print_compilation_unit
from slither.slithir.variables import Constant

SOURCE = """
pragma solidity 0.8.19;
contract A {
    bytes32 constant SLOT = keccak256("my.slot");
    function f() public pure returns (uint256) {
        return uint256(keccak256("something"));
    }
    function g() public pure returns (bytes32, bytes32, bytes32) {
        return (keccak256(hex"aaeeaa"), keccak256(bytes("a\\"b\\n")), keccak256(""));
    }
    function h(bytes memory b) public pure returns (bytes32) {
        return keccak256(b);
    }
}
"""


def _hash(data: bytes) -> str:
    return "0x" + keccak.new(digest_bits=256, data=data).digest().hex()


def _hashes(operations: list[Operation]) -> list[Constant]:
    return [
        read
        for operation in operations
        for read in operation.read
        if isinstance(read, Constant) and str(read.type) == "bytes32"
    ]


def _function(functions: Sequence[Function], name: str) -> Function:
    return next(function for function in functions if function.name == name)


def _preimages(function: Function, ssa: bool) -> list[tuple[object, str, str, object]]:
    operations = [
        operation for node in function.nodes for operation in (node.irs_ssa if ssa else node.irs)
    ]
    found: list[tuple[object, str, str, object]] = []
    for constant in _hashes(operations):
        preimage = constant.hash_preimage
        assert preimage is not None, constant.original_value
        found.append((constant.value, constant.original_value, str(preimage.type), preimage.value))
    return found


EXPECTED = {
    "f": [(_hash(b"something"), 'keccak256("something")', "string", "something")],
    "g": [
        (_hash(bytes.fromhex("aaeeaa")), 'keccak256(hex"aaeeaa")', "string", "0xaaeeaa"),
        (_hash(b'a"b\n'), 'keccak256(bytes("a\\"b\\n"))', "bytes", 'a"b\n'),
        (_hash(b""), 'keccak256("")', "string", ""),
    ],
    "slitherConstructorConstantVariables": [
        (_hash(b"my.slot"), 'keccak256("my.slot")', "string", "my.slot")
    ],
}


def test_keccak_of_literals_is_a_constant(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        contract = slither.get_contract_from_name("A")[0]
        for name, expected in EXPECTED.items():
            function = _function(contract.functions, name)
            calls = [ir for node in function.nodes for ir in node.irs]
            assert not any(isinstance(ir, SolidityCall) for ir in calls), name
            assert sorted(_preimages(function, ssa=False)) == sorted(expected), name
            assert sorted(_preimages(function, ssa=True)) == sorted(expected), name
        hashed = _function(contract.functions, "h")
        assert any(isinstance(ir, SolidityCall) for node in hashed.nodes for ir in node.irs)


def test_keccak_origin_survives_the_text_round_trip(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        [compilation_unit] = slither.compilation_units
        for ssa in (False, True):
            text = print_compilation_unit(compilation_unit, ssa=ssa)
            assert 'orig("keccak256(\\"something\\")")' in text
            rebuilt = build_compilation_unit(text)
            [contract] = [c for c in rebuilt.contracts if c.name == "A"]
            for name, expected in EXPECTED.items():
                function = _function(contract.functions, name)
                assert sorted(_preimages(function, ssa=ssa)) == sorted(expected), name


def test_hash_preimage_of_other_constants() -> None:
    """Only a bytes32 whose origin is the keccak256 of a literal it is the hash of has one"""
    assert Constant("something").hash_preimage is None
    forged = Constant("0x" + "00" * 32, ElementaryType("bytes32"), None, 'keccak256("x")')
    assert forged.hash_preimage is None
