"""A modifier invocation whose arguments name a contract (`m(Lib.f())`) is a modifier call, not
a call of that contract's constructor"""

SOURCE = """
pragma solidity 0.8.19;

library Lib {
    function empty() internal pure returns (bytes calldata data) {
        assembly { data.offset := 0 data.length := 0 }
    }
}

contract Base {
    constructor(uint) {}
}

contract C is Base {
    modifier only(uint kind, bytes calldata data) { require(kind > data.length); _; }
    constructor() Base(1) {}
    function f() public only(1, Lib.empty()) {}
}
"""


def test_modifier_arguments_are_not_base_constructor_calls(slither_from_solidity_source):
    with slither_from_solidity_source(SOURCE, "0.8.19") as slither:
        contract = slither.get_contract_from_name("C")[0]
        f = next(f for f in contract.functions if f.name == "f")
        assert [m.modifier.name for m in f.modifiers_statements] == ["only"]
        assert f.explicit_base_constructor_calls_statements == []
        constructor = contract.constructors_declared
        calls = constructor.explicit_base_constructor_calls_statements
        assert [c.modifier.name for c in calls] == ["Base"]
