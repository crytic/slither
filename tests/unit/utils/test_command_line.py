"""Tests for slither/utils/command_line.py"""

import argparse
import json
import os
import sys
from pathlib import Path

import pytest

from slither.__main__ import parse_filter_paths
from slither.utils.command_line import DEFAULT_CONFIG_FILENAMES, read_config_file

SLITHIR_VAULT = Path(__file__).parents[1] / "slithir" / "text" / "test_data" / "vault.slithir"


@pytest.fixture
def in_tmp_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _write_json(path, data):
    path.write_text(json.dumps(data))


def test_read_config_file_autodetects_config_json(in_tmp_cwd):
    _write_json(in_tmp_cwd / "slither.config.json", {"exclude_low": True})
    args = argparse.Namespace(config_file=None, exclude_low=False)
    read_config_file(args)
    assert args.config_file == "slither.config.json"
    assert args.exclude_low is True


def test_read_config_file_autodetects_conf_json(in_tmp_cwd):
    _write_json(in_tmp_cwd / "slither.conf.json", {"exclude_low": True})
    args = argparse.Namespace(config_file=None, exclude_low=False)
    read_config_file(args)
    assert args.config_file == "slither.conf.json"
    assert args.exclude_low is True


def test_read_config_file_prefers_config_over_conf(in_tmp_cwd):
    _write_json(in_tmp_cwd / "slither.config.json", {"exclude_low": True})
    _write_json(in_tmp_cwd / "slither.conf.json", {"exclude_low": False})
    args = argparse.Namespace(config_file=None, exclude_low=False)
    read_config_file(args)
    assert args.config_file == "slither.config.json"
    assert args.exclude_low is True


def test_read_config_file_no_default_present(in_tmp_cwd):
    args = argparse.Namespace(config_file=None)
    read_config_file(args)
    assert args.config_file is None


def test_default_filenames_constant():
    assert DEFAULT_CONFIG_FILENAMES == ("slither.config.json", "slither.conf.json")


def test_filter_paths_from_config_must_be_a_string(in_tmp_cwd):
    # A list in the config file used to be silently dropped, disabling the filter
    _write_json(in_tmp_cwd / "slither.config.json", {"filter_paths": ["lib", "test"]})
    args = argparse.Namespace(config_file=None, filter_paths=None, include_paths=None)
    read_config_file(args)
    with pytest.raises(ValueError, match="filter_paths"):
        parse_filter_paths(args, True)


def test_filter_paths_split_on_commas():
    args = argparse.Namespace(filter_paths="lib,test", include_paths=None)
    assert parse_filter_paths(args, True) == ["lib", "test"]
    assert parse_filter_paths(args, False) == []


def test_json_compilations_of_slithir_text(monkeypatch, tmp_path):
    # SlithIR text has no compilation: exporting compilations failed an assert and no JSON
    # was written
    import slither.__main__ as slither_main

    output = tmp_path / "out.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "slither",
            str(SLITHIR_VAULT),
            "--json",
            str(output),
            "--json-types",
            "compilations,detectors",
            "--detect",
            "low-level-calls",
        ],
    )
    detectors, printers = slither_main.get_detectors_and_printers()
    with pytest.raises(SystemExit):
        slither_main.main_impl(all_detector_classes=detectors, all_printer_classes=printers)
    results = json.loads(output.read_text())
    assert results["success"] is True
    assert results["results"]["compilations"] == []
    assert results["results"]["detectors"][0]["check"] == "low-level-calls"


class _NotADetector:
    pass


class _FakeEntryPoint:
    name = "fake-plugin"

    @staticmethod
    def load():
        return lambda: ([_NotADetector], [])


def test_plugin_error_names_the_wrong_class(monkeypatch):
    # The error message used to name None instead of the offending class
    import slither.__main__ as slither_main

    monkeypatch.setattr(slither_main.metadata, "entry_points", lambda group: [_FakeEntryPoint()])
    with pytest.raises(ValueError, match="_NotADetector"):
        slither_main.get_detectors_and_printers()
