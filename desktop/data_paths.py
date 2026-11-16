from __future__ import annotations

import os
import sys
from pathlib import Path


def resolve_data_root(executable_dir: Path | None = None) -> Path:
    """Select the authoritative writable data root for a source or frozen build."""
    override = os.environ.get("ICPLATO_HOME")
    if override:
        return Path(override).expanduser().resolve()

    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[1]

    exe_dir = (executable_dir or Path(sys.executable).resolve().parent).resolve()
    candidates = (exe_dir.parent.parent, exe_dir.parent, exe_dir)
    for candidate in candidates:
        if (candidate / "backend" / "app" / "main.py").is_file() and \
                (candidate / "projects").is_dir():
            return candidate
    return exe_dir
