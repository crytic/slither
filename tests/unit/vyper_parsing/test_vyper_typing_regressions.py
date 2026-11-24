"""Regressions found while typing slither/vyper_parsing strictly with ty."""

from unittest.mock import MagicMock

import pytest

from slither.core.declarations.function_contract import FunctionContract
from slither.vyper_parsing.ast.types import (
    Arguments,
    Attribute,
    FunctionDef,
    Name,
    Pass,
)
from slither.vyper_parsing.declarations.function import FunctionVyper


def test_import_of_unmodeled_builtin_interface(slither_from_vyper_source):
    # vyper.interfaces ERC165/ERC721/ERC4626 are not modeled; importing one used to append a
    # list to the module body and fail with ValueError("Unknown contract node: ", [])
    with slither_from_vyper_source(
        """
from vyper.interfaces import ERC165

@view
@external
def supportsInterface(interface_id: bytes4) -> bool:
    return True
"""
    ) as sl:
        names = [c.name for c in sl.contracts]
        assert "ERC165" not in names
        assert len(names) == 1
        assert sl.contracts[0].get_function_from_signature("supportsInterface(bytes4)")


def test_event_source_mapping(slither_from_vyper_source):
    # EventDef's src/node_id were unpacked with "*" instead of "**", so every Vyper event got
    # src == "src" and an empty source mapping
    with slither_from_vyper_source(
        """
event Transfer:
    sender: indexed(address)
    value: uint256

@external
def f():
    log Transfer(msg.sender, 1)
"""
    ) as sl:
        event = sl.contracts[0].events[0]
        assert event.name == "Transfer"
        assert event.source_mapping.lines == [2, 3, 4]
        assert event.source_mapping.length > 0


def test_decorator_on_empty_function_has_no_none_nodes(slither_from_vyper_source):
    # A decorated function whose body is "pass" has no entry point; its ModifierStatements
    # used to hold entry_point=None and nodes=[None]
    with slither_from_vyper_source(
        """
@external
@nonreentrant("lock")
def f():
    pass

@external
@nonreentrant("lock")
def g() -> uint256:
    return 1
"""
    ) as sl:
        contract = sl.contracts[0]
        f = contract.get_function_from_signature("f()")
        assert not f.is_implemented
        assert f.modifiers_statements == []
        g = contract.get_function_from_signature("g()")
        assert [m.name for m in g.modifiers] == ["nonreentrant(lock)"]
        for statement in g.modifiers_statements:
            assert statement.entry_point is not None
            assert all(node is not None for node in statement.nodes)


def test_unknown_decorator_raises_value_error():
    # The error message used to read decorator.id on a node that is neither Name nor Call,
    # raising AttributeError instead of the intended ValueError
    decorator = Attribute("-1:-1:-1", -1, value=Name("-1:-1:-1", -1, "a"), attr="b")
    function_def = FunctionDef(
        "-1:-1:-1",
        -1,
        doc_string=None,
        name="f",
        args=Arguments("-1:-1:-1", -1, args=[], default=None, defaults=[]),
        returns=None,
        body=[Pass("-1:-1:-1", -1)],
        decorators=[decorator],
        pos=None,
    )
    function = FunctionContract(MagicMock())
    with pytest.raises(ValueError, match="Unknown decorator"):
        FunctionVyper(function, function_def, MagicMock())
