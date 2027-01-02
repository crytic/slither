from collections import defaultdict

import pytest

from slither.tools.erc_conformance.erc.erc20 import check_erc20
from slither.tools.erc_conformance.erc.erc1155 import check_erc1155
from slither.tools.erc_conformance.erc.ercs import generic_erc_checks
from slither.utils.erc import ERCS

SOURCE = """
contract Base {}
contract Left is Base {}
contract Right is Base {}
contract Bottom is Left, Right {}
"""


@pytest.mark.parametrize(
    "check",
    [
        lambda contract, ret: generic_erc_checks(contract, *ERCS["ERC20"], ret),
        check_erc20,
        check_erc1155,
    ],
    ids=["generic", "erc20", "erc1155"],
)
def test_derived_contracts_are_checked_once(check, slither_from_solidity_source):
    with slither_from_solidity_source(SOURCE) as sl:
        ret = defaultdict(list)
        check(sl.get_contract_from_name("Base")[0], ret)

    results = [
        (result["elements"][0]["name"], result["description"])
        for category in ret.values()
        for result in category
    ]
    assert {name for name, _ in results} == {"Base", "Left", "Right", "Bottom"}
    assert len(results) == len(set(results))
