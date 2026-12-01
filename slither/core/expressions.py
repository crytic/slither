"""The former location of slither.hir, kept for code written against it: each
`slither.core.expressions.X`, submodules included, is `slither.hir.X`. Import slither.hir."""

import importlib
import pkgutil
import sys

import slither.hir
from slither.hir import *  # noqa: F403

for _submodule in pkgutil.iter_modules(slither.hir.__path__):
    sys.modules[f"{__name__}.{_submodule.name}"] = importlib.import_module(
        f"slither.hir.{_submodule.name}"
    )
