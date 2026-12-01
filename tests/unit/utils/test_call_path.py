"""Call paths of the loop detectors (slither.utils.call_path): the steps from the entry point,
in the flow format, and the loop each reported node runs in."""

from slither import Slither
from slither.detectors.statements.calls_in_loop import MultipleCallsInLoop, _is_external_call
from slither.utils.loops import operations_in_loops

SOURCE = """
pragma solidity 0.8.20;
interface I { function f() external; }
contract D {
    I[] targets;
    function doWhile() external {
        uint i;
        do { for (uint j = 0; j < 2; j++) {} helper(i); i++; } while (i < targets.length);
    }
    function nested() external { uint k; while (k < 3) { k++; mid(k); } }
    function direct() external { for (uint i; i < targets.length; i++) { targets[i].f(); } }
    function noLoop() external { helper(0); }
    function mid(uint k) internal { helper(k); }
    function helper(uint i) internal { targets[i].f(); }
}
"""


def _steps(path) -> list[tuple[str, str]]:
    return [(step.kind, step.node.source_text) for step in path.steps]


def test_paths_name_the_loop_and_each_call_site(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.20") as slither:
        contract = slither.get_contract_from_name("D")[0]
        paths = {
            path.entry_point.name: path
            for _, _, path in operations_in_loops(contract, _is_external_call)
        }
    assert sorted(paths) == ["direct", "doWhile", "nested"]
    # The outer loop's condition, not the nested for's
    assert _steps(paths["doWhile"]) == [("loop", "i < targets.length"), ("call", "helper(i)")]
    assert _steps(paths["nested"]) == [
        ("loop", "k < 3"),
        ("call", "mid(k)"),
        ("call", "helper(k)"),
    ]
    assert not paths["direct"].through_calls


def test_findings_carry_the_path_as_a_flow(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.20") as slither:
        slither.register_detector(MultipleCallsInLoop)
        first = slither.run_detectors()[0]
    paths = [r["additional_fields"]["call_path"] for r in first if "additional_fields" in r]
    # direct() reports the call in the entry point itself: no path
    assert len(first) == 3 and len(paths) == 2
    nested = next(p for p in paths if p["source"] == "D.nested()")
    assert [s["additional_fields"]["flow_kind"] for s in nested["steps"]] == [
        "loop",
        "call",
        "call",
    ]
    assert [s["name"] for s in nested["steps"]] == ["k < 3", "mid(k)", "helper(k)"]
    assert nested["sink"]["name"] == "targets[i].f()"
    assert "call path from D.nested():" in next(
        r["description"] for r in first if "D.nested()" in r["description"]
    )


def test_paths_are_deterministic(tmp_path, solc_binary_path) -> None:
    source = tmp_path / "D.sol"
    source.write_text(SOURCE)
    outputs = []
    for _ in range(2):
        slither = Slither(source.as_posix(), solc=solc_binary_path("0.8.20"))
        slither.register_detector(MultipleCallsInLoop)
        results = slither.run_detectors()[0]
        outputs.append([(r["id"], r.get("additional_fields")) for r in results])
    assert outputs[0] == outputs[1]
