#!/usr/bin/env python3
"""
Transparent virtualenv bootstrap for StarFinder CLI test scripts.

When a test script in `tests/` is invoked with the global system `python3`
(where `sys.prefix == sys.base_prefix`), this module re-executes it via
`os.execv()` using `pi-server/venv/bin/python3` (if present), preserving all
original CLI arguments (`sys.argv`).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

_ENV_GUARD = "_STARFINDER_VENV_BOOTSTRAPPED"


def find_venv_python(repo_root: Optional[Path] = None) -> Optional[Path]:
    root = Path(repo_root) if repo_root else Path(__file__).resolve().parent.parent
    venv_dir = root / "pi-server" / "venv"
    for rel in (
        Path("bin") / "python3",
        Path("bin") / "python",
        Path("Scripts") / "python.exe",
    ):
        cand = venv_dir / rel
        if cand.is_file():
            return cand
    return None


def ensure_venv(repo_root: Optional[Path] = None) -> bool:
    """
    Re-exec into `pi-server/venv` if running under global Python and the venv exists.
    Returns True if already inside a venv or no re-exec was needed.
    """
    if os.environ.get(_ENV_GUARD) == "1":
        return False
    if sys.prefix != sys.base_prefix:
        return False

    venv_py = find_venv_python(repo_root)
    if venv_py is None:
        return False

    try:
        if Path(sys.executable).resolve() == venv_py.resolve():
            return False
    except OSError:
        pass

    os.environ[_ENV_GUARD] = "1"
    os.execv(str(venv_py), [str(venv_py), *sys.argv])
    return True  # unreachable


ensure_venv()
