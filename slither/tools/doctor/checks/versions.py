from importlib import metadata
import json
from typing import Any
from urllib.request import urlopen

from packaging.version import parse, Version

from slither.utils.colors import yellow, green


def get_installed_version(name: str) -> Version | None:
    try:
        return parse(metadata.version(name))
    except metadata.PackageNotFoundError:
        return None


def get_github_version(name: str) -> Version | None:
    try:
        with urlopen(
            f"https://api.github.com/repos/crytic/{name}/releases/latest", timeout=10
        ) as response:
            text = response.read()
            data = json.loads(text)
            return parse(data["tag_name"])
    except Exception:
        return None


def show_versions(**_kwargs: Any) -> None:
    versions = {
        "Slither": (get_installed_version("slither-analyzer"), get_github_version("slither")),
        "crytic-compile": (
            get_installed_version("crytic-compile"),
            get_github_version("crytic-compile"),
        ),
        "solc-select": (get_installed_version("solc-select"), get_github_version("solc-select")),
    }

    outdated = []
    all_known = True
    for name, (installed, latest) in versions.items():
        if installed is None or latest is None:
            all_known = False
            color = yellow
        elif installed < latest:
            outdated.append(name)
            color = yellow
        else:
            color = green
        installed_text = str(installed) if installed is not None else "not installed"
        latest_text = str(latest) if latest is not None else "unknown"
        print(f"{name + ':':<16}{color(installed_text):<16} (latest is {latest_text})")

    if outdated:
        print()
        print(
            yellow(
                f"Please update {', '.join(outdated)} to the latest release before creating a bug report."
            )
        )
    elif all_known:
        print()
        print(green("Your tools are up to date."))
