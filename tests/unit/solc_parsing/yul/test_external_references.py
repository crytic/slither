"""
Inline assembly binds a Solidity name to the declaration solc reports in the block's
externalReferences, not by name, and a Yul declaration takes precedence over a builtin of a later
EVM version.
"""

from pathlib import Path

from slither import Slither
from slither.core.cfg.node import NodeType
from slither.core.cfg.scope import Scope
from slither.core.declarations import Function

TEST_DATA = Path(__file__).resolve().parent / "test_data"


def _assembly_expressions(function: Function) -> list[str]:
    return [
        str(node.expression)
        for node in function.nodes
        if node.type is NodeType.EXPRESSION
        and node.expression is not None
        and isinstance(node.scope, Scope)
        and node.scope.is_yul
    ]


def _function(slither: Slither, name: str) -> Function:
    function = slither.get_contract_from_name("C")[0].get_function_from_signature(name)
    assert function is not None
    return function


def test_assembly_references(solc_binary_path) -> None:
    slither = Slither(
        (TEST_DATA / "external_references.sol").as_posix(),
        solc=solc_binary_path("0.8.28"),
        solc_args="--evm-version berlin",
        disallow_partial=True,
    )
    # The inner x, which slither renames as it shadows the outer one
    assert _assembly_expressions(_function(slither, "shadowed()")) == ["r = x_scope_0"]
    assert _assembly_expressions(_function(slither, "suffixes(uint256[])")) == [
        "s = x",
        "o = 0",
        "n = c.length",
        "co = c.offset",
    ]
    assert _assembly_expressions(_function(slither, "pointer()")) == [
        "addr = fp.address",
        "sel = fp.selector",
    ]
    assert _assembly_expressions(_function(slither, "writes(uint256[])")) == [
        "fp.address = 0",
        "c.length = 1",
    ]
    # basefee is the Yul function, prevrandao the Yul variable, not the builtins of later EVMs
    builtin_names = _function(slither, "builtinNames()")
    assert _assembly_expressions(builtin_names) == [
        "prevrandao_builtinNames_asm_0 = sload(uint256)(0)",
        "r = basefee() + prevrandao_builtinNames_asm_0",
    ]
    calls = [ir.function.name for n in builtin_names.nodes for ir in n.internal_calls]
    assert "basefee" in calls
