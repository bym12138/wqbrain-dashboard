#!/usr/bin/env python3
"""Back up private research files that git deliberately ignores.

Creates `backups/private/<timestamp>.zip` when something changed and keeps the newest 60.
Credentials are never included. `alpha_db.json` is left out because `./run_evolve_skill.py`
can rebuild it from the platform.

Restore one file:  unzip -o backups/private/<file>.zip config/alpha_notes.json
"""

from __future__ import annotations

import hashlib
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "backups" / "private"
KEEP = 60
SOURCES = [
    "config/alpha_notes.json",
    "config/mining_playbooks.json",
    "config/research_journal.md",
    "config/delay0_research_backlog.json",
    "logs/quick_sim_state.json",
    "logs/batches/*.json",
]


def collect() -> dict[str, bytes]:
    files = {p for pattern in SOURCES for p in ROOT.glob(pattern) if p.is_file()}
    return {str(p.relative_to(ROOT)): p.read_bytes() for p in sorted(files)}


def main() -> int:
    data = collect()
    digest = hashlib.sha256(b"".join(k.encode() + b"\0" + hashlib.sha256(v).digest() for k, v in data.items())).hexdigest()
    DEST.mkdir(parents=True, exist_ok=True)
    old = sorted(DEST.glob("*.zip"))
    if old:
        with zipfile.ZipFile(old[-1]) as z:
            if z.comment.decode() == digest:
                print(f"备份：内容没变，沿用 {old[-1].name}")
                return 0
    target = DEST / f"{datetime.now():%Y%m%d-%H%M%S}.zip"
    tmp = target.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in data.items():
            z.writestr(name, body)
        z.comment = digest.encode()
    tmp.replace(target)
    for p in old[: max(0, len(old) + 1 - KEEP)]:
        p.unlink()
    print(f"备份：{len(data)} 个文件 → {target.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
