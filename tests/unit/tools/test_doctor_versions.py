from packaging.version import Version
import pytest

from slither.tools.doctor.checks import versions


@pytest.mark.parametrize(
    ("installed", "latest", "expected", "update"),
    [
        (None, "2", "not installed", False),
        ("1", None, "unknown", False),
        ("1", "2", "latest is 2", True),
        ("2", "2", "Your tools are up to date.", False),
        ("3", "2", "Your tools are up to date.", False),
    ],
)
def test_doctor_version_status(monkeypatch, capsys, installed, latest, expected, update):
    monkeypatch.setattr(
        versions, "get_installed_version", lambda name: Version(installed) if installed else None
    )
    monkeypatch.setattr(
        versions, "get_github_version", lambda name: Version(latest) if latest else None
    )
    versions.show_versions()
    report = capsys.readouterr().out
    assert expected in report
    assert ("Please update" in report) == update
    if installed is None or latest is None:
        assert "Your tools are up to date." not in report
        assert "None" not in report
