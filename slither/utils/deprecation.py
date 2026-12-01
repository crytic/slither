import warnings


def warn_deprecated(name: str, replacement: str) -> None:
    """Warn the caller of a deprecated API (stacklevel: the caller's caller)"""
    warnings.warn(
        f"{name} is deprecated and will be removed: read the IR ({replacement}) instead",
        DeprecationWarning,
        stacklevel=3,
    )
