#!/usr/bin/env python3
"""Minimal, rock-solid daily WorldQuant BRAIN Streak keeper for macOS launchd.

Behavior:
1. Checks whether any simulation already exists today in US Eastern time
   (`America/New_York`, handling EST/EDT automatically) across IS + OS.
2. If already simulated today, logs SKIP and exits 0 cleanly.
3. Otherwise submits one lightweight, fast-finishing expression (`rank(-returns)`
   on USA/TOP3000/delay=1) to keep the daily Streak alive, records the date into
   `logs/quick_sim_state.json`, refreshes `dashboard/index.html`, and sends a
   macOS desktop notification.

Designed to be safe under macOS `launchd` wake-from-sleep: retries briefly if
Wi-Fi is still reconnecting after lid-open.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG_FILE = PROJECT_ROOT / "config" / "brain_user_config.json"
DEFAULT_STATE_FILE = PROJECT_ROOT / "logs" / "quick_sim_state.json"
DEFAULT_LOG_FILE = PROJECT_ROOT / "logs" / "daily_streak.log"

API_BASE = "https://api.worldquantbrain.com"
ET_TZ = ZoneInfo("America/New_York")
BJT_TZ = ZoneInfo("Asia/Shanghai")

SIMPLE_EXPRESSION = "rank(-returns)"
SIMPLE_SETTINGS: dict[str, Any] = {
    "instrumentType": "EQUITY",
    "region": "USA",
    "universe": "TOP3000",
    "delay": 1,
    "decay": 0,
    "neutralization": "MARKET",
    "truncation": 0.08,
    "pasteurization": "ON",
    "unitHandling": "VERIFY",
    "nanHandling": "ON",
    "language": "FASTEXPR",
    "testPeriod": "P1Y",
    "visualization": False,
}


def _ensure_venv() -> None:
    if os.environ.get("_WQB_STREAK_REEXEC") == "1":
        return
    if importlib.util.find_spec("requests") is not None:
        return
    venv_python = PROJECT_ROOT / ".venv" / "bin" / "python"
    if venv_python.exists():
        os.environ["_WQB_STREAK_REEXEC"] = "1"
        os.execv(str(venv_python), [str(venv_python), *sys.argv])


def _now_et() -> datetime:
    return datetime.now(ET_TZ)


def _now_bjt() -> datetime:
    return datetime.now(BJT_TZ)


def _parse_et_date(iso_ts: str | None) -> str | None:
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        return dt.astimezone(ET_TZ).date().isoformat()
    except Exception:
        return None


def _log(log_path: Path | None, msg: str) -> None:
    ts_bjt = _now_bjt().strftime("%Y-%m-%d %H:%M:%S %Z")
    ts_et = _now_et().strftime("%Y-%m-%d %H:%M %Z")
    line = f"[{ts_bjt} | ET {ts_et}] {msg}"
    print(line, flush=True)
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def _notify_macos(title: str, subtitle: str, message: str) -> None:
    if sys.platform != "darwin":
        return
    safe_t = title.replace('"', "'")
    safe_s = subtitle.replace('"', "'")
    safe_m = message.replace('"', "'")
    script = f'display notification "{safe_m}" with title "{safe_t}" subtitle "{safe_s}"'
    try:
        subprocess.run(["/usr/bin/osascript", "-e", script], check=False, timeout=5)
    except Exception:
        pass


def _load_credentials(config_path: Path) -> tuple[str, str]:
    u = os.environ.get("WQ_BRAIN_USERNAME", "").strip()
    p = os.environ.get("WQ_BRAIN_PASSWORD", "").strip()
    if u and p:
        return u, p
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    creds = raw.get("credentials") or {}
    email = str(creds.get("email") or "").strip()
    password = str(creds.get("password") or "").strip()
    if not email or not password:
        raise ValueError(f"Empty BRAIN credentials in {config_path}")
    return email, password


def _build_session_with_wakeup_retry(config_path: Path, log_path: Path | None):
    import requests
    from requests.auth import HTTPBasicAuth

    username, password = _load_credentials(config_path)
    wait_schedule = (10, 20, 30)
    last_exc: Exception | None = None

    for attempt in range(len(wait_schedule) + 1):
        try:
            session = requests.Session()
            session.auth = HTTPBasicAuth(username, password)
            session.headers.update(
                {
                    "Accept": "application/json;version=2.0",
                    "Content-Type": "application/json",
                }
            )
            resp = session.post(f"{API_BASE}/authentication", timeout=(10, 30))
            if resp.status_code != 201:
                raise RuntimeError(f"BRAIN auth failed: HTTP {resp.status_code}")
            return session
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            last_exc = exc
            if attempt < len(wait_schedule):
                delay = wait_schedule[attempt]
                _log(log_path, f"Network not ready (wake-from-sleep?); retrying in {delay}s...")
                time.sleep(delay)
            else:
                raise
    raise RuntimeError(f"Auth failed: {last_exc}")


def _check_today_et(session, today_et: str) -> list[dict[str, Any]]:
    resp = session.get(
        f"{API_BASE}/users/self/alphas",
        params={"limit": 15, "offset": 0, "order": "-dateCreated"},
        timeout=(10, 60),
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Query recent alphas failed: HTTP {resp.status_code}")
    results = resp.json().get("results", []) or []
    return [
        {"id": a.get("id"), "dateCreated": a.get("dateCreated"), "status": a.get("status")}
        for a in results
        if _parse_et_date(a.get("dateCreated")) == today_et
    ]


def _fetch_recent_submissions(session, limit: int = 20) -> list[dict[str, Any]] | None:
    """Latest formally submitted alphas (`submit_alpha`), newest first. None on failure."""
    try:
        resp = session.get(
            f"{API_BASE}/users/self/alphas",
            params={"limit": limit, "offset": 0, "status!": "UNSUBMITTED", "order": "-dateSubmitted"},
            timeout=(10, 60),
        )
        if resp.status_code != 200:
            return None
        out = []
        for a in resp.json().get("results", []) or []:
            if not a.get("dateSubmitted"):
                continue
            is_ = a.get("is") or {}
            out.append(
                {
                    "id": a.get("id"),
                    "status": a.get("status"),
                    "date_submitted": a.get("dateSubmitted"),
                    "sharpe": is_.get("sharpe"),
                    "fitness": is_.get("fitness"),
                }
            )
        return out
    except Exception:
        return None


def _run_simple_sim(session, timeout_seconds: int = 240) -> dict[str, Any]:
    payload = {
        "type": "REGULAR",
        "settings": SIMPLE_SETTINGS,
        "regular": SIMPLE_EXPRESSION,
    }
    resp = session.post(f"{API_BASE}/simulations", json=payload, timeout=(10, 60))
    if resp.status_code == 429:
        wait_s = int(resp.headers.get("Retry-After", 10))
        time.sleep(max(2, min(wait_s, 30)))
        resp = session.post(f"{API_BASE}/simulations", json=payload, timeout=(10, 60))
    if resp.status_code != 201:
        raise RuntimeError(f"Simulation create failed: HTTP {resp.status_code} {resp.text[:200]}")

    location = resp.headers.get("Location")
    if not location:
        raise RuntimeError("Missing Location header after simulation create")
    sim_url = location if location.startswith("http") else f"{API_BASE}{location}"

    deadline = time.monotonic() + timeout_seconds
    sim_data: dict[str, Any] = {}
    while time.monotonic() < deadline:
        poll = session.get(sim_url, timeout=(10, 60))
        if poll.status_code not in (200, 201):
            raise RuntimeError(f"Poll failed: HTTP {poll.status_code}")
        if poll.text.strip():
            sim_data = poll.json()
            st = sim_data.get("status")
            if st == "COMPLETE":
                break
            if st in ("ERROR", "FAILED"):
                raise RuntimeError(f"Simulation error: {sim_data.get('message', st)}")
        retry_after = poll.headers.get("Retry-After")
        sleep_s = 5.0
        if retry_after:
            try:
                sleep_s = max(2.0, min(float(retry_after), 15.0))
            except ValueError:
                pass
        time.sleep(sleep_s)
    else:
        raise TimeoutError(f"Simulation timed out after {timeout_seconds}s")

    alpha_id = sim_data.get("alpha")
    if not alpha_id:
        raise RuntimeError(f"Completed without alpha ID: {sim_data}")
    alpha_resp = session.get(f"{API_BASE}/alphas/{alpha_id}", timeout=(10, 60))
    if alpha_resp.status_code != 200:
        return {"id": alpha_id}
    return alpha_resp.json()


def _record_state_and_refresh_dashboard(
    state_path: Path,
    et_date: str,
    action: str,
    alpha_id: str | None = None,
    reason: str | None = None,
    submissions: list[dict[str, Any]] | None = None,
) -> None:
    state: dict[str, Any] = {"completed": {}, "runs": []}
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state.setdefault("completed", {})
            state.setdefault("runs", [])
        except Exception:
            pass

    entry: dict[str, Any] = {
        "action": action,
        "source": "daily_streak_launchd",
        "et_date": et_date,
        "recorded_at_bjt": _now_bjt().isoformat(timespec="seconds"),
    }
    if alpha_id:
        entry["alpha_id"] = alpha_id
        entry["expression"] = SIMPLE_EXPRESSION
        entry["url"] = f"https://platform.worldquantbrain.com/alpha/{alpha_id}"
    if reason:
        entry["reason"] = reason

    state["runs"].append(entry)
    state["runs"] = state["runs"][-200:]
    if submissions is not None:
        state["submissions"] = {
            "synced_at": datetime.now(ET_TZ).isoformat(timespec="seconds"),
            "items": submissions,
        }
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(".tmp.json")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(state_path)

    # Both are conveniences: neither may ever break the Streak itself.
    for script in ("build_dashboard.py", "backup_private.py"):
        try:
            subprocess.run(
                [sys.executable, str(PROJECT_ROOT / script)],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                timeout=60,
                check=False,
            )
        except Exception:
            pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Minimal daily BRAIN Streak keeper for launchd.")
    parser.add_argument("--check", action="store_true", help="Local preflight check (no network).")
    parser.add_argument("--dry-run", action="store_true", help="Check API for ET today without simulating.")
    parser.add_argument("--force", action="store_true", help="Run simple simulation even if ET today already exists.")
    parser.add_argument("--no-notify", action="store_true", help="Disable macOS desktop notification.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_FILE)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE_FILE)
    parser.add_argument("--log-file", type=Path, default=DEFAULT_LOG_FILE)
    return parser.parse_args()


def main() -> int:
    _ensure_venv()
    args = parse_args()
    today_et = _now_et().date().isoformat()

    if args.check:
        _load_credentials(args.config)
        print(f"Preflight OK | Python={sys.executable} | ET date={today_et} | expr={SIMPLE_EXPRESSION}")
        return 0

    try:
        session = _build_session_with_wakeup_retry(args.config, args.log_file)
        existing = _check_today_et(session, today_et)
        if existing and not args.force:
            ids = ", ".join(str(x["id"]) for x in existing[:3])
            msg = f"SKIP: Already simulated on ET {today_et} ({ids})"
            _log(args.log_file, msg)
            if not args.dry_run:
                _record_state_and_refresh_dashboard(
                    args.state, today_et, "skipped", reason=msg,
                    submissions=_fetch_recent_submissions(session),
                )
            return 0

        if args.dry_run:
            _log(args.log_file, f"DRY-RUN: ET {today_et} not simulated yet; would run `{SIMPLE_EXPRESSION}`")
            return 0

        _log(args.log_file, f"ET {today_et} not simulated yet -> running `{SIMPLE_EXPRESSION}`...")
        alpha = _run_simple_sim(session)
        alpha_id = alpha.get("id")
        is_ = alpha.get("is") or {}
        _log(
            args.log_file,
            f"DONE: Streak secured for ET {today_et} | alpha={alpha_id} | "
            f"sharpe={is_.get('sharpe')} fitness={is_.get('fitness')} "
            f"url=https://platform.worldquantbrain.com/alpha/{alpha_id}",
        )
        _record_state_and_refresh_dashboard(
            args.state, today_et, "simulated", alpha_id=alpha_id,
            submissions=_fetch_recent_submissions(session),
        )
        if not args.no_notify:
            _notify_macos(
                "WQ BRAIN Streak 已保活",
                f"美东 {today_et}",
                f"已完成简单模拟 {alpha_id}（{SIMPLE_EXPRESSION}）",
            )
        return 0
    except Exception as exc:
        _log(args.log_file, f"ERROR: {exc}")
        if not args.no_notify:
            _notify_macos("WQ BRAIN Streak 异常", f"美东 {today_et}", str(exc)[:120])
        return 1


if __name__ == "__main__":
    sys.exit(main())
