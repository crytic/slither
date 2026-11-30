"""
Typed access to the fields of solc's JSON AST.

Every accessor checks the JSON type of the field it reads and raises a ParsingError naming the AST
node and the field when the AST does not have the expected shape.
"""

from typing import TypeGuard

from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.ast.nodes import JsonDict
from slither.solc_parsing.exceptions import ParsingError


def is_json_dict(value: object) -> TypeGuard[JsonDict]:
    return isinstance(value, dict)


def is_json_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def describe(raw: JsonDict) -> str:
    kind = raw.get("nodeType", raw.get("name", "<unknown node>"))
    return f"{kind} (src {raw.get('src', '?')})"


def unexpected(raw: JsonDict, key: str, expected: str) -> ParsingError:
    found = repr(raw.get(key, "<missing>"))[:80]
    return ParsingError(
        f"Unexpected solc AST: {describe(raw)}: {key} should be {expected}, got {found}"
    )


def as_dict(value: object, context: str) -> JsonDict:
    if not is_json_dict(value):
        raise ParsingError(f"Unexpected solc AST: expected a JSON object in {context}")
    return value


def get_str(raw: JsonDict, key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str):
        raise unexpected(raw, key, "a string")
    return value


def opt_str(raw: JsonDict, key: str) -> str | None:
    value = raw.get(key)
    if value is not None and not isinstance(value, str):
        raise unexpected(raw, key, "a string")
    return value


def get_int(raw: JsonDict, key: str) -> int:
    value = raw.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise unexpected(raw, key, "an integer")
    return value


def opt_int(raw: JsonDict, key: str) -> int | None:
    if raw.get(key) is None:
        return None
    return get_int(raw, key)


def get_bool(raw: JsonDict, key: str) -> bool:
    value = raw.get(key)
    if not isinstance(value, bool):
        raise unexpected(raw, key, "a boolean")
    return value


def opt_bool(raw: JsonDict, key: str) -> bool | None:
    if raw.get(key) is None:
        return None
    return get_bool(raw, key)


def get_dict(raw: JsonDict, key: str) -> JsonDict:
    value = raw.get(key)
    if not is_json_dict(value):
        raise unexpected(raw, key, "an object")
    return value


def opt_dict(raw: JsonDict, key: str) -> JsonDict | None:
    if raw.get(key) is None:
        return None
    return get_dict(raw, key)


def get_list(raw: JsonDict, key: str) -> list[object]:
    value = raw.get(key)
    if not is_json_list(value):
        raise unexpected(raw, key, "a list")
    return value


def opt_list(raw: JsonDict, key: str) -> list[object] | None:
    if raw.get(key) is None:
        return None
    return get_list(raw, key)


def get_dicts(raw: JsonDict, key: str) -> list[JsonDict]:
    return [as_dict(item, describe(raw)) for item in get_list(raw, key)]


def get_optional_dicts(raw: JsonDict, key: str) -> list[JsonDict | None]:
    """List of objects where null entries are allowed, as in a tuple's components."""
    return [None if item is None else as_dict(item, describe(raw)) for item in get_list(raw, key)]


def get_strs(raw: JsonDict, key: str) -> list[str]:
    values = get_list(raw, key)
    if not all(isinstance(value, str) for value in values):
        raise unexpected(raw, key, "a list of strings")
    return [str(value) for value in values]


def get_ints(raw: JsonDict, key: str) -> list[int]:
    values = get_list(raw, key)
    ints = [value for value in values if isinstance(value, int) and not isinstance(value, bool)]
    if len(ints) != len(values):
        raise unexpected(raw, key, "a list of integers")
    return ints


def get_exported_symbols(raw: JsonDict) -> dict[str, list[int]]:
    exported = opt_dict(raw, "exportedSymbols")
    if exported is None:
        return {}
    return {name: get_ints(exported, name) for name in exported}


def get_documentation(raw: JsonDict) -> str | None:
    """Documentation is a string in old solc versions and a StructuredDocumentation since 0.6.9."""
    documentation = raw.get("documentation")
    if documentation is None or isinstance(documentation, str):
        return documentation
    return get_str(as_dict(documentation, describe(raw)), "text")


def tuple_type_components(type_string: str) -> list[str]:
    """
    The component types of solc's "tuple(T1,T2,...)", none for "tuple()". A component can be a
    tuple itself, empty where a component is omitted ("tuple(,uint256)"), or a string literal type
    with commas or parentheses, as in 'literal_string "a,(b"'.
    """
    inner = type_string.removeprefix("tuple(").removesuffix(")")
    if not inner:
        return []
    components: list[str] = []
    depth, quoted, start = 0, False, 0
    for index, char in enumerate(inner):
        if char == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            components.append(inner[start:index])
            start = index + 1
    components.append(inner[start:])
    return components


def get_common_type(raw: JsonDict) -> str | None:
    common_type = opt_dict(raw, "commonType")
    if common_type is None:
        return None
    return opt_str(common_type, "typeString")


def get_unit_alias(raw: JsonDict) -> str | None:
    """solc reports an import without alias with an empty unitAlias."""
    return opt_str(raw, "unitAlias") or None


def state_mutability(raw: JsonDict) -> str:
    """
    stateMutability was added in solc 0.4.16; older versions only have payable and constant, which
    the compact AST of solc 0.4.12 to 0.4.15 names isDeclaredConst.
    """
    mutability = opt_str(raw, "stateMutability")
    if mutability is not None:
        return mutability
    if raw.get("payable"):
        return "payable"
    if raw.get("constant") or raw.get("isDeclaredConst"):
        return "view"
    return "nonpayable"


def variable_mutability(raw: JsonDict) -> str:
    """mutability was added in solc 0.6.5; older versions only have constant."""
    mutability = opt_str(raw, "mutability")
    if mutability is not None:
        return mutability
    return "constant" if raw.get("constant") else "mutable"


def function_kind(raw: JsonDict, name: str) -> str:
    """kind was added in solc 0.5.0; before, constructors were flagged with isConstructor."""
    kind = opt_str(raw, "kind")
    if kind is not None:
        return kind
    if raw.get("isConstructor"):
        return "constructor"
    return "fallback" if name == "" else "function"


def function_visibility(raw: JsonDict) -> str:
    """Very old solc versions only have the public flag."""
    visibility = opt_str(raw, "visibility")
    if visibility is not None:
        return visibility
    public = opt_bool(raw, "public")
    if public is None:
        return "public"
    return "public" if public else "private"


def get_external_references(raw: JsonDict) -> dict[str, n.ExternalReference]:
    """
    The Solidity declarations the identifiers of an InlineAssembly refer to, by location of the
    identifier. solc < 0.6 lists them as {name: reference}, later versions as references.
    """
    references: dict[str, n.ExternalReference] = {}
    items = raw.get("externalReferences")
    # The legacy AST of solc >= 0.6 reports [null]
    for item in items if isinstance(items, list) else []:
        if item is None:
            continue
        if not is_json_dict(item):
            raise ParsingError(f"Unexpected solc AST: external reference {item!r}")
        reference = item if "declaration" in item else next(iter(item.values()))
        if not is_json_dict(reference):
            raise ParsingError(f"Unexpected solc AST: external reference {describe(item)}")
        suffix = opt_str(reference, "suffix")
        if suffix is None and opt_bool(reference, "isSlot") is True:
            suffix = "slot"
        if suffix is None and opt_bool(reference, "isOffset") is True:
            suffix = "offset"
        declaration = get_int(reference, "declaration")
        references[get_str(reference, "src")] = n.ExternalReference(
            declaration=declaration, suffix=suffix
        )
    return references
