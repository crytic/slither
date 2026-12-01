"""
NatSpec comments of declarations (https://docs.soliditylang.org/en/latest/natspec-format.html)

solc gives the text of the `///` or `/** */` comment of a contract, function, modifier, event,
error or state variable; this splits it into its tags.
"""

import re
from dataclasses import dataclass, field

_TAG = re.compile(r"^@(\S+)\s*(.*)$")


@dataclass(slots=True)
class NatSpec:
    """The tags of a NatSpec comment. A text before any tag is the notice."""

    title: str | None = None
    author: str | None = None
    notice: str | None = None
    dev: str | None = None
    # @param name description, by name
    params: dict[str, str] = field(default_factory=dict)
    # @return descriptions, in order
    returns: list[str] = field(default_factory=list)
    inheritdoc: str | None = None
    # @custom:name value, by name (several values for a repeated tag)
    custom: dict[str, list[str]] = field(default_factory=dict)


def _lines(text: str) -> list[str]:
    """The lines of the comment text, without the leading `*` of block comments"""
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("*"):
            line = line[1:].strip()
        lines.append(line)
    return lines


def _add(natspec: NatSpec, tag: str, value: str) -> None:
    if tag == "param":
        name, _, description = value.partition(" ")
        natspec.params[name] = description.strip()
    elif tag == "return":
        natspec.returns.append(value)
    elif tag.startswith("custom:"):
        natspec.custom.setdefault(tag[len("custom:") :], []).append(value)
    elif tag in ("title", "author", "notice", "dev", "inheritdoc"):
        previous = getattr(natspec, tag)
        setattr(natspec, tag, value if previous is None else f"{previous}\n{value}")


def parse_natspec(text: str | None) -> NatSpec | None:
    """The NatSpec tags of a comment text, None without comment"""
    if text is None:
        return None
    natspec = NatSpec()
    tag, value = "notice", []
    for line in _lines(text):
        match = _TAG.match(line)
        if match is None:
            if line:
                value.append(line)
            continue
        if value:
            _add(natspec, tag, " ".join(value))
        tag, value = match.group(1), [match.group(2)] if match.group(2) else []
    if value:
        _add(natspec, tag, " ".join(value))
    return natspec
