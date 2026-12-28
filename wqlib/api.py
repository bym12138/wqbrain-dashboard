"""Thin BRAIN API client: one login per process, retry, parallel reads.

There is deliberately no submit function here. Submitting is always a manual step.
"""

from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterable

import requests
from requests.auth import HTTPBasicAuth

from .core import PROJECT_ROOT, summarize_checks

API_BASE = "https://api.worldquantbrain.com"
CONFIG_PATH = Path(os.environ.get("MCP_CONFIG_FILE") or PROJECT_ROOT / "config" / "brain_user_config.json")
READ_WORKERS = 3


class BrainError(RuntimeError):
    pass


def load_credentials() -> tuple[str, str]:
    for u, p in (("WQ_BRAIN_USERNAME", "WQ_BRAIN_PASSWORD"), ("BRAIN_EMAIL", "BRAIN_PASSWORD")):
        if os.environ.get(u, "").strip() and os.environ.get(p, "").strip():
            return os.environ[u].strip(), os.environ[p].strip()
    creds = json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("credentials") or {}
    email, password = str(creds.get("email") or "").strip(), str(creds.get("password") or "").strip()
    if not email or not password or email == "your_email@example.com":
        raise BrainError(f"{CONFIG_PATH} 里没有可用的 BRAIN 账号")
    return email, password


class Brain:
    def __init__(self) -> None:
        self.s = requests.Session()
        self.s.auth = HTTPBasicAuth(*load_credentials())
        self.s.headers.update({"Accept": "application/json;version=2.0", "Content-Type": "application/json"})
        self._login_lock = threading.Lock()
        self._login()

    def _login(self) -> None:
        r = self.s.post(f"{API_BASE}/authentication", timeout=(10, 30))
        if r.status_code != 201:
            raise BrainError(f"BRAIN 登录失败：HTTP {r.status_code}")

    def request(self, method: str, url: str, tries: int = 5, **kw: Any) -> requests.Response:
        full = url if url.startswith("http") else API_BASE + url
        for i in range(tries):
            last = i == tries - 1
            try:
                r = self.s.request(method, full, timeout=(10, 60), **kw)
            except requests.exceptions.ConnectTimeout:
                if last:
                    raise
                time.sleep(2**i)
                continue
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
                # The server may already have accepted a POST; blindly repeating it would run twice.
                if last or method != "GET":
                    raise
                time.sleep(2**i)
                continue
            if r.status_code == 429 and not last:
                time.sleep(_retry_after(r, 5, 30))
                continue
            if r.status_code == 401 and not last:
                with self._login_lock:
                    self._login()
                continue
            return r
        raise BrainError(f"{method} {url} 重试 {tries} 次仍失败")

    def get_json(self, url: str, max_wait: float = 45, **kw: Any) -> dict[str, Any]:
        """GET that also waits out BRAIN's 'empty 200 + Retry-After' while it computes."""
        deadline = time.monotonic() + max_wait
        while True:
            r = self.request("GET", url, **kw)
            if r.status_code != 200:
                raise BrainError(f"GET {url}: HTTP {r.status_code}")
            if r.text.strip():
                return r.json()
            if time.monotonic() > deadline:
                raise BrainError(f"GET {url}: 等待 {max_wait:.0f}s 仍无结果")
            time.sleep(_retry_after(r, 1, 5))

    # ---- reads
    def all_alphas(self, page: int = 100) -> list[dict[str, Any]]:
        def fetch(offset: int) -> dict[str, Any]:
            return self.get_json("/users/self/alphas", params={"limit": page, "offset": offset, "order": "dateCreated"})

        first = fetch(0)
        total = int(first.get("count") or 0)
        rest = self.parallel(fetch, range(page, total, page))
        seen: dict[str, dict[str, Any]] = {}
        for doc in [first, *rest]:
            if isinstance(doc, Exception):
                raise doc
            for a in doc.get("results") or []:
                seen[a["id"]] = a
        if len(seen) < total:
            raise BrainError(f"alpha 列表不完整：平台 {total} 条，只取到 {len(seen)} 条")
        return list(seen.values())

    def alpha(self, aid: str) -> dict[str, Any]:
        return self.get_json(f"/alphas/{aid}")

    def pnl(self, aid: str) -> list[tuple[str, float]]:
        doc = self.get_json(f"/alphas/{aid}/recordsets/pnl")
        names = [str(p.get("name", "")).lower() for p in doc["schema"]["properties"]]
        di = names.index("date")
        pi = next(i for i, n in enumerate(names) if n in ("pnl", "cum_pnl"))
        return sorted((str(r[di]), float(r[pi])) for r in doc.get("records") or [] if r[pi] is not None)

    def self_correlation(self, aid: str) -> tuple[float | None, list[tuple[str, float]]]:
        doc = self.get_json(f"/alphas/{aid}/correlations/self")
        names = [str(p.get("name", "")).lower() for p in doc["schema"]["properties"]]
        ii, ci = names.index("id"), names.index("correlation")
        return doc.get("max"), [(r[ii], float(r[ci])) for r in doc.get("records") or []]

    def parallel(self, fn: Callable[[Any], Any], items: Iterable[Any], workers: int = READ_WORKERS) -> list[Any]:
        """Run reads concurrently; a failed item yields its exception instead of aborting the rest."""

        def safe(x: Any) -> Any:
            try:
                return fn(x)
            except Exception as exc:  # reported by the caller
                return exc

        with ThreadPoolExecutor(workers) as ex:
            return list(ex.map(safe, items))

    # ---- simulation
    def start_simulation(self, expression: str, settings: dict[str, Any]) -> str:
        body = {"type": "REGULAR", "settings": settings, "regular": expression}
        r = self.request("POST", "/simulations", tries=12, json=body)
        if r.status_code != 201 or not r.headers.get("Location"):
            raise BrainError(f"创建模拟失败：HTTP {r.status_code} {r.text[:200]}")
        return r.headers["Location"]

    def wait_simulation(self, location: str, max_wait: float = 600) -> str:
        deadline = time.monotonic() + max_wait
        while time.monotonic() < deadline:
            r = self.request("GET", location)
            if r.status_code != 200:
                raise BrainError(f"查询模拟失败：HTTP {r.status_code}")
            doc = r.json() if r.text.strip() else {}
            status = doc.get("status")
            if doc.get("alpha"):
                return doc["alpha"]
            if status in ("ERROR", "FAILED", "FAIL", "CANCELLED"):
                raise BrainError(f"模拟 {status}：{doc.get('message') or ''}")
            time.sleep(_retry_after(r, 2, 10))
        raise TimeoutError(f"等待 {max_wait:.0f}s 仍未完成")


def _retry_after(r: requests.Response, lo: float, hi: float) -> float:
    try:
        return max(lo, min(float(r.headers.get("Retry-After", lo)), hi))
    except ValueError:
        return lo


def snapshot(alpha: dict[str, Any]) -> dict[str, Any]:
    """API alpha -> flat record stored in alpha_db.json (PnL is attached separately)."""
    is_, train, test = (alpha.get(k) or {} for k in ("is", "train", "test"))
    regular = alpha.get("regular")
    return {
        "status": alpha.get("status"),
        "grade": alpha.get("grade"),
        "date_created": alpha.get("dateCreated"),
        "date_submitted": alpha.get("dateSubmitted"),
        "single_dataset": any(
            isinstance(c, dict) and c.get("id") == "DATA_USAGE:SINGLE_DATA_SET" for c in alpha.get("classifications") or []
        ),
        "expression": regular.get("code") if isinstance(regular, dict) else str(regular or ""),
        "operator_count": regular.get("operatorCount") if isinstance(regular, dict) else None,
        "settings": alpha.get("settings") or {},
        "sharpe": is_.get("sharpe"),
        "train_sharpe": train.get("sharpe"),
        "test_sharpe": test.get("sharpe"),
        "fitness": is_.get("fitness"),
        "returns": is_.get("returns"),
        "turnover": is_.get("turnover"),
        "drawdown": is_.get("drawdown"),
        "margin": is_.get("margin"),
        "long_count": is_.get("longCount"),
        "short_count": is_.get("shortCount"),
        "checks": summarize_checks(is_.get("checks")),
    }
