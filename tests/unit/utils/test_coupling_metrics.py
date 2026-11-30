from slither.utils.ck import CKMetrics
from slither.utils.martin import MartinMetrics

# `this.f()` targets the contract itself, not a dependency: the metrics counted it as a call to a
# contract named "address"
SOURCE = """
pragma solidity 0.8.28;
contract B {
    function g() external {}
}
contract A {
    B b;
    function f() external {}
    function h() external {
        this.f();
        b.g();
    }
}
"""


def test_coupling_names_the_called_contracts(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        contracts = slither.contracts
        martin = MartinMetrics(contracts)
        assert (martin.contract_metrics["A"].ce, martin.contract_metrics["A"].ca) == (1, 0)
        # f and h, plus the call to B.g
        assert CKMetrics(contracts).contract_metrics["A"].rfc == 3
