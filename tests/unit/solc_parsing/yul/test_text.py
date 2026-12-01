"""The Yul AST of inline assembly parsed from its text (solc < 0.6, crytic/slither#1775), checked
against the Yul AST solc >= 0.6 gives for the same source."""

import dataclasses
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from slither.solc_parsing.ast import yul_nodes as y
from slither.solc_parsing.ast.compact import convert_yul_block
from slither.solc_parsing.yul.text import parse_assembly

# Functional style that every solc from 0.6 accepts as is
SHARED = """
pragma solidity >=0.6.0;
contract C {
    uint256 stored;
    function f(uint256 a, bytes memory data) public returns (uint256 r, uint256 s) {
        assembly {
            let x := add(a, 0x20)
            let y, z
            r := mul(x, 2) // a comment
            /* a block
               comment */
            function g(u, v) -> w, q { w := add(u, v) q := 1 }
            y, z := g(x, 3)
            if lt(y, 10) { s := y }
            switch z
            case 0 { s := 1 }
            case 0x10 { s := 2 }
            default { s := 3 }
            for { let i := 0 } lt(i, 4) { i := add(i, 1) } {
                if eq(i, 2) { continue }
                if gt(i, 3) { break }
                mstore(add(data, i), "ab")
            }
            sstore(0, r)
        }
    }
}
"""

# Fields the conversion to SlithIR reads (slither/solc_parsing/yul/parse_yul.py)
_KEYS = (
    "nodeType",
    "src",
    "name",
    "value",
    "kind",
    "statements",
    "variables",
    "variable_names",
    "expression",
    "function_name",
    "arguments",
    "condition",
    "body",
    "cases",
    "pre",
    "post",
    "parameters",
    "return_variables",
)


def _as_dict(node: Any) -> Any:
    """The typed Yul node as nested dicts of its fields, with its type as nodeType"""
    if isinstance(node, list):
        return [_as_dict(item) for item in node]
    if not isinstance(node, y.YulNode):
        return node
    raw = {field.name: _as_dict(getattr(node, field.name)) for field in dataclasses.fields(node)}
    return {"nodeType": type(node).__name__, **raw}


def _shape(ast: Any) -> Any:
    if isinstance(ast, list):
        return [_shape(item) for item in ast]
    if not isinstance(ast, dict):
        return ast
    return {key: _shape(ast[key]) for key in _KEYS if key in ast and ast[key] not in (None, [])}


def _differences(left: Any, right: Any, path: str = "") -> list[str]:
    if isinstance(left, dict) and isinstance(right, dict):
        return [
            d
            for key in sorted(set(left) | set(right), key=str)
            for d in _differences(left.get(key), right.get(key), f"{path}.{key}")
        ]
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        return [
            d
            for i, (a, b) in enumerate(zip(left, right, strict=True))
            for d in _differences(a, b, f"{path}[{i}]")
        ]
    if left == right or (path.endswith(".src") and _truncated(left, right)):
        return []
    return [f"{path}: {left!r} != {right!r}"]


def _src_differences(left: Any, right: Any, path: str = "") -> list[str]:
    if isinstance(left, dict) and isinstance(right, dict):
        found = [] if left.get("src") == right.get("src") else [f"{path}.src"]
        return found + [
            d
            for key in sorted(set(left) & set(right), key=str)
            if key != "src"
            for d in _src_differences(left[key], right[key], f"{path}.{key}")
        ]
    if isinstance(left, list) and isinstance(right, list):
        return [
            d
            for i, (a, b) in enumerate(zip(left, right, strict=True))
            for d in _src_differences(a, b, f"{path}[{i}]")
        ]
    return []


def _truncated(ours: Any, theirs: Any) -> bool:
    """solc < 0.8 gives an `if` statement and a multiple assignment the location of their
    first token only (`if`, `y,`); solc 0.8 and the text parser give the whole statement."""
    if not isinstance(ours, str) or not isinstance(theirs, str):
        return False
    start, length, _ = ours.split(":")
    their_start, their_length, _ = theirs.split(":")
    return start == their_start and int(their_length) <= 3 < int(length)


def _inline_assemblies(ast: Any) -> list[dict[str, Any]]:
    if isinstance(ast, list):
        return [found for item in ast for found in _inline_assemblies(item)]
    if not isinstance(ast, dict):
        return []
    if ast.get("nodeType") == "InlineAssembly":
        return [ast]
    return [found for value in ast.values() for found in _inline_assemblies(value)]


@pytest.mark.parametrize("version", ["0.6.12", "0.7.6", "0.8.30"])
def test_text_parse_matches_solc_yul_ast(version: str, solc_binary_path, tmp_path: Path) -> None:
    solc = solc_binary_path(version)
    standard = {
        "language": "Solidity",
        "sources": {"C.sol": {"content": SHARED}},
        "settings": {"outputSelection": {"*": {"": ["ast"]}}},
    }
    output = subprocess.run(
        [solc, "--standard-json"],
        input=json.dumps(standard),
        capture_output=True,
        check=True,
        text=True,
        cwd=tmp_path,
    )
    compiled = json.loads(output.stdout)
    errors = [e for e in compiled.get("errors", []) if e["severity"] == "error"]
    assert not errors, errors
    ast = compiled["sources"]["C.sol"]["ast"]
    [assembly] = _inline_assemblies(ast)
    # Both sides typed: solc's Yul AST through the compact converter
    expected = _as_dict(convert_yul_block(assembly["AST"]))
    block = parse_assembly(SHARED.encode(), assembly["src"])
    assert block is not None
    parsed = _as_dict(block)
    # solc's file index is that of the compilation; the text parser takes the statement's
    differences = _differences(_shape(parsed), _shape(expected))
    if version.startswith("0.8"):
        # solc 0.8 locates every statement in full: no truncation is accepted
        differences += _src_differences(_shape(parsed), _shape(expected))
    assert differences == []


@pytest.mark.parametrize(
    "assembly",
    [
        "assembly { 0x20 pop }",
        "assembly { x: jump(x) }",
        "assembly { 1 =: y }",
        "assembly { dup1 }",
        "assembly { mstore }",
    ],
)
def test_instructional_style_is_not_parsed(assembly: str) -> None:
    source = f"contract C {{ function f() public {{ {assembly} }} }}"
    start = source.index("assembly")
    end = source.rindex("}", 0, source.rindex("}"))
    assert parse_assembly(source.encode(), f"{start}:{end - start}:0") is None


def test_legacy_builtins_without_parentheses() -> None:
    source = "assembly { let r := delegatecall(gas, a, 0, calldatasize, 0, 0) x := sha3(0, 32) }"
    block = parse_assembly(source.encode(), f"0:{len(source)}:0")
    assert block is not None
    let, assign = block.statements
    assert isinstance(let, y.YulVariableDeclaration) and isinstance(assign, y.YulAssignment)
    call = let.value
    assert isinstance(call, y.YulFunctionCall) and call.function_name.name == "delegatecall"
    gas, address = call.arguments[:2]
    assert isinstance(gas, y.YulFunctionCall) and gas.function_name.name == "gas"
    assert address == y.YulIdentifier(src=address.src, name="a")
    assert isinstance(assign.value, y.YulFunctionCall)
    assert assign.value.function_name.name == "keccak256"


ZOS_PROXY = """
pragma solidity ^0.5.0;
contract ZosProxy {
  bytes32 internal constant IMPLEMENTATION_SLOT = 0x7050c9e0f4ca769c69bd3a8ef740bc37934f8e2c036e5a723fd8ee048ed3f8c3;
  function () payable external { _fallback(); }
  function _implementation() internal view returns (address impl) {
    bytes32 slot = IMPLEMENTATION_SLOT;
    assembly { impl := sload(slot) }
  }
  function _delegate(address implementation) internal {
    assembly {
      calldatacopy(0, 0, calldatasize)
      let result := delegatecall(gas, implementation, 0, calldatasize, 0, 0)
      returndatacopy(0, 0, returndatasize)
      switch result
      case 0 { revert(0, returndatasize) }
      default { return(0, returndatasize) }
    }
  }
  function _fallback() internal { _delegate(_implementation()); }
}
"""


def test_data_dependency_through_legacy_assembly(slither_from_solidity_source) -> None:
    """crytic/slither#1775: the implementation delegated to comes from IMPLEMENTATION_SLOT,
    through `impl := sload(slot)` in solc 0.5 assembly"""
    from slither.analyses.data_dependency.data_dependency import get_dependencies

    with slither_from_solidity_source(ZOS_PROXY, "0.5.17") as slither:
        contract = slither.get_contract_from_name("ZosProxy")[0]
        delegate = contract.get_function_from_signature("_delegate(address)")
        dependencies = {str(d) for d in get_dependencies(delegate.parameters[0], contract)}
        assert {"IMPLEMENTATION_SLOT", "slot", "impl"} <= dependencies
        calls = [ir.function.name for node in delegate.nodes for ir in node.solidity_calls]
        assert "delegatecall(uint256,uint256,uint256,uint256,uint256,uint256)" in calls
