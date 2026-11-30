import json
from pathlib import Path
from subprocess import PIPE, Popen
from slither import Slither

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"
STORAGE_TEST_ROOT = Path(TEST_DATA_DIR, "storage_layout")


def test_storage_layout(solc_binary_path):
    _test_storage_layout(solc_binary_path, "0.8.10", "storage_layout-0.8.10.sol")


def test_storage_layout_unpackable_arrays(solc_binary_path):
    # address[3] needs 3 slots, uint24[21] needs 3, a single-member enum needs 1 byte
    _test_storage_layout(solc_binary_path, "0.8.10", "storage_layout_arrays-0.8.10.sol")


def test_custom_storage_layout(solc_binary_path):
    _test_storage_layout(solc_binary_path, "0.8.33", "storage_layout-0.8.33.sol")


def test_erc7201_storage_layout(solc_binary_path):
    # 0.8.35 erc7201 comptime builtin used as the base slot of `layout at`
    _test_storage_layout(solc_binary_path, "0.8.35", "storage_layout-0.8.35.sol")


def _test_storage_layout(solc_binary_path, solc_version, test_file):
    # the storage layout has not yet changed between solidity versions so we will test with one version of the compiler
    solc_path = solc_binary_path(solc_version)
    test_item = Path(STORAGE_TEST_ROOT, test_file).as_posix()

    sl = Slither(test_item, disallow_partial=True, solc=solc_path)

    with Popen([solc_path, test_item, "--storage-layout"], stdout=PIPE) as process:
        assert process.stdout is not None
        for line in process.stdout:  # parse solc output
            if '{"storage":[{' in line.decode("utf-8"):  # find the storage layout
                layout = iter(json.loads(line)["storage"])
                while True:
                    try:
                        for contract in sl.contracts:
                            curr_var = next(layout)
                            var_name = curr_var["label"]
                            sl_name = contract.variables_as_dict[var_name]
                            slot, offset = contract.compilation_unit.storage_layout_of(
                                contract, sl_name
                            )
                            assert slot == int(curr_var["slot"])
                            assert offset == int(curr_var["offset"])
                    except StopIteration:
                        break
                    except KeyError as e:
                        print(f"not found {e} ")
        process.communicate()
        assert process.returncode == 0


def test_storage_layout_after_initialized_fixed_array_0_4(slither_from_solidity_source):
    """crytic/slither#2215: the layout of a contract with an initialized fixed array, solc 0.4"""
    source = """
pragma solidity 0.4.23;
contract C {
    uint256[12] private c = [4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48];
    uint256 private d;
    function get() public view returns (uint256) { return c[3] + d; }
}
"""
    with slither_from_solidity_source(source, "0.4.23") as sl:
        contract = sl.get_contract_from_name("C")[0]
        unit = contract.compilation_unit
        slots = {v.name: unit.storage_layout_of(contract, v) for v in contract.state_variables}
        assert slots == {"c": (0, 0), "d": (12, 0)}
