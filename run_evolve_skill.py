#!/usr/bin/env python3
"""One-click sync: alpha_db.json, private research journal, dashboard and backup.

Reuses WorldQuant BRAIN credentials from `<workspace>/config/brain_user_config.json`
(or `MCP_CONFIG_FILE` / environment variables) without duplicating secrets into
`credential.txt`, defaults to `--apply` mode, and writes timestamped run logs to
`<workspace>/logs/evolve_skill.log`.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG_FILE = PROJECT_ROOT / "config" / "brain_user_config.json"
DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "evolve_skill.log"
SKILL_DIR = PROJECT_ROOT / ".agents" / "skills" / "wq-alpha-research"
EVOLVE_SCRIPT = SKILL_DIR / "scripts" / "evolve_skill.py"
SKILL_MD = SKILL_DIR / "SKILL.md"
ALPHA_DB = SKILL_DIR / "alpha_db.json"

PLACEHOLDER_EMAILS = {"", "your_email@example.com", "your_username"}
PLACEHOLDER_PASSWORDS = {"", "your_password"}


def _ensure_venv() -> None:
    """Re-exec with the project's .venv Python if required deps are missing."""
    if os.environ.get("_WQB_EVOLVE_REEXEC") == "1":
        return
    if (
        importlib.util.find_spec("requests") is not None
        and importlib.util.find_spec("numpy") is not None
    ):
        return
    venv_python = PROJECT_ROOT / ".venv" / "bin" / "python"
    if venv_python.exists():
        os.environ["_WQB_EVOLVE_REEXEC"] = "1"
        os.execv(str(venv_python), [str(venv_python), *sys.argv])


def _load_credentials(config_path: Path) -> tuple[str, str, str]:
    """Load credentials in memory and return (username, password, source_desc)."""
    wq_user = os.environ.get("WQ_BRAIN_USERNAME", "").strip()
    wq_pass = os.environ.get("WQ_BRAIN_PASSWORD", "").strip()
    if wq_user and wq_pass:
        return wq_user, wq_pass, "env:WQ_BRAIN_USERNAME/WQ_BRAIN_PASSWORD"

    brain_email = os.environ.get("BRAIN_EMAIL", "").strip()
    brain_pass = os.environ.get("BRAIN_PASSWORD", "").strip()
    if brain_email and brain_pass:
        return brain_email, brain_pass, "env:BRAIN_EMAIL/BRAIN_PASSWORD"

    if not config_path.is_file():
        raise FileNotFoundError(
            f"BRAIN config file not found: {config_path}. "
            "Configure config/brain_user_config.json or set WQ_BRAIN_USERNAME/WQ_BRAIN_PASSWORD."
        )

    raw = json.loads(config_path.read_text(encoding="utf-8"))
    creds = raw.get("credentials") or {}
    email = str(creds.get("email") or "").strip()
    password = str(creds.get("password") or "").strip()

    if email in PLACEHOLDER_EMAILS or password in PLACEHOLDER_PASSWORDS:
        raise ValueError(
            f"Credentials in {config_path} are empty or still using placeholder values."
        )

    return email, password, str(config_path)


def _run_preflight(config_path: Path, log_path: Path | None) -> int:
    """Validate local paths, Python dependencies, and credential availability without network."""
    errors: list[str] = []

    if not EVOLVE_SCRIPT.is_file():
        errors.append(f"Missing evolve script: {EVOLVE_SCRIPT}")
    if not SKILL_MD.is_file():
        errors.append(f"Missing SKILL.md: {SKILL_MD}")

    for pkg in ("requests", "numpy"):
        if importlib.util.find_spec(pkg) is None:
            errors.append(f"Missing Python dependency '{pkg}' in {sys.executable}")

    cred_source = "unknown"
    try:
        _, _, cred_source = _load_credentials(config_path)
    except Exception as exc:
        errors.append(str(exc))

    if errors:
        print("Preflight check FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("Preflight check PASSED:")
    print(f"  Python:        {sys.executable}")
    print(f"  Credentials:   loaded OK ({cred_source})")
    print(f"  Evolve script: {EVOLVE_SCRIPT}")
    print(f"  SKILL.md:      {SKILL_MD}")
    print(f"  alpha_db.json: {'exists' if ALPHA_DB.exists() else 'not initialized yet (first run will create bulk snapshot)'}")
    print(f"  Log file:      {log_path if log_path is not None else 'disabled (--no-log)'}")
    return 0


def _run_evolve(
    config_path: Path,
    apply_changes: bool,
    log_path: Path | None,
) -> int:
    if not EVOLVE_SCRIPT.is_file():
        print(f"Error: evolve script not found at {EVOLVE_SCRIPT}", file=sys.stderr)
        return 1

    username, password, cred_source = _load_credentials(config_path)

    env = os.environ.copy()
    env["WQ_BRAIN_USERNAME"] = username
    env["WQ_BRAIN_PASSWORD"] = password
    env["PYTHONUNBUFFERED"] = "1"

    cmd = [sys.executable, str(EVOLVE_SCRIPT)]
    if apply_changes:
        cmd.append("--apply")

    mode_label = "apply" if apply_changes else "dry-run"
    start_ts = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    header = (
        f"\n{'=' * 72}\n"
        f"[{start_ts}] wq-alpha-research evolve start | mode={mode_label} | creds={cred_source}\n"
        f"{'=' * 72}\n"
    )

    log_handle = None
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_handle = log_path.open("a", encoding="utf-8")

    def _emit(text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()
        if log_handle is not None:
            log_handle.write(text)
            log_handle.flush()

    proc: subprocess.Popen[str] | None = None
    try:
        _emit(header)
        proc = subprocess.Popen(
            cmd,
            cwd=str(SKILL_DIR),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            _emit(line)
        rc = proc.wait()
        end_ts = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
        footer = f"[{end_ts}] wq-alpha-research evolve finished | exit_code={rc}\n"
        _emit(footer)
        if rc == 0 and apply_changes:
            dash_script = PROJECT_ROOT / "build_dashboard.py"
            if dash_script.is_file():
                dash_proc = subprocess.run(
                    [sys.executable, str(dash_script)],
                    cwd=str(PROJECT_ROOT),
                    capture_output=True,
                    text=True,
                )
                if dash_proc.stdout:
                    _emit(dash_proc.stdout)
                if dash_proc.returncode != 0:
                    _emit(f"[dashboard warning] {dash_proc.stderr}")
            backup = subprocess.run(
                [sys.executable, str(PROJECT_ROOT / "backup_private.py")],
                cwd=str(PROJECT_ROOT), capture_output=True, text=True,
            )
            _emit(backup.stdout or f"[backup warning] {backup.stderr}")
        if log_path is not None:
            print(f"Log saved to: {log_path}")
        return rc
    except KeyboardInterrupt:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        end_ts = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
        _emit(f"[{end_ts}] wq-alpha-research evolve interrupted by user\n")
        return 130
    finally:
        if log_handle is not None:
            log_handle.close()


def parse_args() -> argparse.Namespace:
    default_config = Path(os.environ.get("MCP_CONFIG_FILE") or str(DEFAULT_CONFIG_FILE))
    parser = argparse.ArgumentParser(
        description=(
            "Sync all alphas, the private journal, the dashboard and the backup. "
            "Defaults to --apply mode and writes logs to logs/evolve_skill.log."
        )
    )
    parser.add_argument(
        "--dry-run",
        "--preview",
        dest="dry_run",
        action="store_true",
        help="Preview the journal entry without writing any file.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify local config, dependencies, and paths without contacting BRAIN API.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=default_config,
        help=f"Path to BRAIN user config JSON (default: {DEFAULT_CONFIG_FILE}).",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=DEFAULT_LOG_FILE,
        help=f"Log file path (default: {DEFAULT_LOG_FILE}).",
    )
    parser.add_argument(
        "--no-log",
        action="store_true",
        help="Disable writing output to the log file.",
    )
    return parser.parse_args()


def main() -> int:
    _ensure_venv()
    args = parse_args()
    log_path = None if args.no_log else args.log_file
    if args.check:
        return _run_preflight(args.config, log_path)
    return _run_evolve(
        config_path=args.config,
        apply_changes=not args.dry_run,
        log_path=log_path,
    )


if __name__ == "__main__":
    sys.exit(main())
