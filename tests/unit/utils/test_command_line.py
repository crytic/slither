"""Tests for slither/utils/command_line.py"""

import argparse
import json

import pytest

from slither.utils.command_line import DEFAULT_CONFIG_FILENAMES, read_config_file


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


@pytest.mark.parametrize("value", [[], None, 1, "invalid"])
def test_config_requires_object(in_tmp_cwd, caplog, value):
    _write_json(in_tmp_cwd / "slither.config.json", value)
    args = argparse.Namespace(config_file=None, exclude_low=False)
    read_config_file(args)
    assert args.exclude_low is False
    assert "slither.config.json" in caplog.text and "JSON object" in caplog.text


@pytest.mark.parametrize(
    ("cli_args", "expected"),
    [
        ([], {"console"}),
        (["--json-types", "timing"], {"timing"}),
        (["--json-types", "detectors,printers"], {"detectors", "printers"}),
    ],
)
def test_config_json_types(in_tmp_cwd, monkeypatch, cli_args, expected):
    from slither.__main__ import parse_args

    _write_json(in_tmp_cwd / "slither.config.json", {"json-types": "console"})
    monkeypatch.setattr("sys.argv", ["slither", "test.sol", *cli_args])
    assert parse_args([], []).json_types == expected
