"""Regressions of the Vyper frontend found while typing slither/vyper_parsing strictly with ty."""


def test_event_source_mapping(slither_from_vyper_source):
    # EventDef's src/node_id were unpacked with "*" instead of "**" in the Vyper 0.3 frontend,
    # so every Vyper event got src == "src" and an empty source mapping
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
