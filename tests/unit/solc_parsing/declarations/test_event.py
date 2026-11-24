"""Events built from the typed AST, in both AST flavors."""

from collections.abc import Callable
from contextlib import AbstractContextManager

import pytest

from slither import Slither

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]

SOURCE = """
event Free(uint256 x) anonymous;
contract C {
    event Named(uint256 indexed x);
    event Anonymous(uint256 indexed a, uint256 indexed b, uint256 indexed c, uint256 indexed d)
        anonymous;
}
"""


@pytest.mark.parametrize(
    ("version", "legacy"), [("0.8.28", False), ("0.7.6", True), ("0.4.24", True)]
)
def test_anonymous_events(
    slither_from_solidity_source: SlitherFromSource, version: str, legacy: bool
) -> None:
    source = (
        SOURCE if version == "0.8.28" else SOURCE.replace("event Free(uint256 x) anonymous;", "")
    )
    with slither_from_solidity_source(source, version, legacy=legacy) as slither:
        contract = slither.get_contract_from_name("C")[0]
        events = {e.name: e.anonymous for e in contract.events}
        assert events == {"Named": False, "Anonymous": True}
        top_level = slither.compilation_units[0].events_top_level
        assert [e.anonymous for e in top_level] == ([True] if version == "0.8.28" else [])
