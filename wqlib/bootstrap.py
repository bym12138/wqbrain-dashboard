"""Standard library only: make sure a script runs on the project's own interpreter."""

from __future__ import annotations

import os
import sys
from pathlib import Path

VENV = Path(__file__).resolve().parent.parent / ".venv"


def ensure_venv() -> None:
    """Re-exec with .venv. Checking for one package is not enough: the system Python may
    happen to have numpy but not requests."""
    python = VENV / "bin" / "python"
    if Path(sys.prefix).resolve() == VENV.resolve() or not python.exists() or os.environ.get("_WQB_REEXEC") == "1":
        return
    os.environ["_WQB_REEXEC"] = "1"
    os.execv(str(python), [str(python), *sys.argv])
