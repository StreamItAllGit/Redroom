# @module: redroom
# @purpose: Package root exposing canonical Redroom version and Foundation SDK path bootstrap.
# @depends-on: pathlib, sys
# @exports: __version__, ensure_foundation_sdk_path
"""Package root exposing canonical Redroom version and Foundation SDK path bootstrap."""

from __future__ import annotations

import pathlib
import sys

__version__ = "0.3.0-alpha.1"


def ensure_foundation_sdk_path() -> pathlib.Path | None:
    """Adds synced Foundation SDK `lib` directory to `sys.path` once across dev and installed layouts."""
    pkg_dir = pathlib.Path(__file__).resolve().parent
    dev_root = pkg_dir.parent
    candidates = (
        dev_root / "lib",
        dev_root.parent / "lib",
    )
    for lib_dir in candidates:
        if (lib_dir / "foundation_core").is_dir():
            lib_str = str(lib_dir)
            if lib_str not in sys.path:
                sys.path.insert(0, lib_str)
            return lib_dir
    return None


ensure_foundation_sdk_path()
