from slither.utils.ck import has_auth
from tests.utils import find_function

SOURCE = """
pragma solidity 0.8.28;
contract C {
    address owner;
    modifier onlyOwner() { require(msg.sender == owner); _; }
    modifier only_owner() { require(msg.sender == owner); _; }
    modifier auth() { require(msg.sender == owner); _; }
    modifier requiresAuth() { require(msg.sender == owner); _; }
    modifier logged() { _; }
    function camel() external onlyOwner {}
    function snake() external only_owner {}
    function plain() external auth {}
    function camelAuth() external requiresAuth {}
    function unprotected() external logged {}
}
"""


def test_has_auth_recognises_owner_and_auth_modifiers(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        protected = {
            name: has_auth(find_function(slither, name))
            for name in ("camel", "snake", "plain", "camelAuth", "unprotected")
        }
    assert protected == {
        "camel": True,
        "snake": True,
        "plain": True,
        "camelAuth": True,
        "unprotected": False,
    }
