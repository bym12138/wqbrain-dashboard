"""Offline logic shared by every script: alpha DB, correlation, checks, stockpile, gate.

Correlation here is trailing ~4Y *daily-return* correlation, aligned by date. It was
verified against the platform's own SELF_CORRELATION figure (0.93 vs 0.9341).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = PROJECT_ROOT / ".agents" / "skills" / "wq-alpha-research"
ALPHA_DB_PATH = SKILL_DIR / "alpha_db.json"
FIELDS_PATH = SKILL_DIR / "references" / "wq_usa_top3000_delay1_data_fields.json"
RULES_PATH = PROJECT_ROOT / "config" / "submission_rules.json"
JOURNAL_PATH = PROJECT_ROOT / "config" / "research_journal.md"

CORR_WINDOW = 1008  # ~4 trading years
MIN_OVERLAP = 250
GRADE_RANK = {"INFERIOR": 0, "AVERAGE": 1, "GOOD": 2, "EXCELLENT": 3, "SPECTACULAR": 4}
# Decided by the platform only at submit time, so never a reason to discard a simulation.
SUBMIT_TIME_CHECKS = {"SELF_CORRELATION", "PROD_CORRELATION"}


# --------------------------------------------------------------------------- storage
def atomic_write_text(path: Path, text: str) -> None:
    """Write via a temp file so an interrupted run can never leave a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def load_db(path: Path = ALPHA_DB_PATH) -> dict[str, Any]:
    if not path.exists():
        return {"version": 2, "last_update": None, "calendars": {}, "alphas": {}}
    db = json.loads(path.read_text(encoding="utf-8"))
    db.setdefault("alphas", {})
    db.setdefault("calendars", {})
    return db


def save_db(db: dict[str, Any], path: Path = ALPHA_DB_PATH) -> None:
    db["version"] = 2
    atomic_write_text(path, json.dumps(db, ensure_ascii=False, separators=(",", ":"), default=str))


def load_rules(path: Path = RULES_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def attach_pnl(db: dict[str, Any], alpha: dict[str, Any], series: list[tuple[str, float]]) -> None:
    """Store PnL on an alpha; the date axis is shared between alphas via `calendars`."""
    if not series:
        alpha.setdefault("pnl", [])
        return
    dates = [d for d, _ in series]
    digest = hashlib.sha1("|".join(dates).encode()).hexdigest()[:8]
    cal_id = f"{dates[0]}_{dates[-1]}_{len(dates)}_{digest}"
    db.setdefault("calendars", {}).setdefault(cal_id, dates)
    alpha["pnl"] = [v for _, v in series]
    alpha["cal"] = cal_id


# --------------------------------------------------------------------------- expression
def strip_comments(expr: str) -> str:
    expr = re.sub(r"/\*.*?\*/", " ", expr or "", flags=re.S)
    expr = re.sub(r"(^|\s)(//|--|#).*", " ", expr)
    return expr


def flat_expr(expr: str, max_len: int | None = None) -> str:
    """Whole expression on one line, comments removed (multi-line alphas stay readable)."""
    out = re.sub(r"\s+", " ", strip_comments(expr)).strip()
    if max_len and len(out) > max_len:
        out = out[: max_len - 1] + "…"
    return out


def normalized_expr(expr: str) -> str:
    return re.sub(r"\s+", "", strip_comments(expr)).rstrip(";")


def family_key(expr: str) -> str:
    """Same idea, different parameters: numbers that are not part of a field name become '#'."""
    return re.sub(r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?", "#", normalized_expr(expr))


SIM_KEYS = (
    "region", "universe", "delay", "decay", "neutralization", "truncation",
    "pasteurization", "nanHandling",
)


def sim_key(expr: str, settings: dict[str, Any]) -> tuple:
    return (normalized_expr(expr),) + tuple(str(settings.get(k)) for k in SIM_KEYS)


@lru_cache(maxsize=1)
def _field_dataset() -> dict[str, str]:
    if not FIELDS_PATH.is_file():
        return {}
    raw = json.loads(FIELDS_PATH.read_text(encoding="utf-8"))
    return {str(f["id"]): str((f.get("dataset") or {}).get("id") or "unknown") for f in raw}


def datasets_of(expr: str) -> list[str]:
    """Datasets actually used, looked up in the local field catalog."""
    catalog = _field_dataset()
    tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", strip_comments(expr)))
    return sorted({catalog[t] for t in tokens if t in catalog})


# --------------------------------------------------------------------------- checks
def summarize_checks(checks: Iterable[dict[str, Any]] | None) -> dict[str, list[Any]]:
    return {c["name"]: [c.get("result"), c.get("value"), c.get("limit")] for c in checks or [] if c.get("name")}


def failed_checks(alpha: dict[str, Any]) -> list[str] | None:
    """Names of failed IS checks; None means the check results were never recorded."""
    checks = alpha.get("checks")
    if not checks:
        return None
    return [n for n, v in checks.items() if v[0] == "FAIL" and n not in SUBMIT_TIME_CHECKS]


def grade_rank(alpha: dict[str, Any]) -> int:
    return GRADE_RANK.get(str(alpha.get("grade") or ""), -1)


# --------------------------------------------------------------------------- returns
class Returns:
    """Daily returns per alpha with date-aligned correlation, cached."""

    def __init__(self, db: dict[str, Any]):
        self.db = db
        self._ret: dict[str, np.ndarray | None] = {}
        self._corr: dict[tuple[str, str], float | None] = {}

    def forget(self, aid: str) -> None:
        self._ret.pop(aid, None)
        self._corr = {k: v for k, v in self._corr.items() if aid not in k}

    def dates(self, aid: str) -> list[str] | None:
        return self.db["calendars"].get(self.db["alphas"][aid].get("cal") or "")

    def daily(self, aid: str) -> np.ndarray | None:
        if aid not in self._ret:
            pnl = self.db["alphas"].get(aid, {}).get("pnl") or []
            self._ret[aid] = np.diff(np.asarray(pnl, dtype=float)) if len(pnl) > MIN_OVERLAP else None
        return self._ret[aid]

    def _aligned(self, a: str, b: str) -> tuple[np.ndarray, np.ndarray] | None:
        ra, rb = self.daily(a), self.daily(b)
        if ra is None or rb is None:
            return None
        ca, cb = self.db["alphas"][a].get("cal"), self.db["alphas"][b].get("cal")
        if ca == cb:
            # Same calendar. Two legacy records without one are comparable only at equal length.
            return (ra, rb) if len(ra) == len(rb) else None
        da, db_ = self.dates(a), self.dates(b)
        if not da or not db_:
            return None
        pos_b = {d: i for i, d in enumerate(db_[1:])}
        pairs = [(i, pos_b[d]) for i, d in enumerate(da[1:]) if d in pos_b]
        if not pairs:
            return None
        ia, ib = zip(*pairs)
        return ra[list(ia)], rb[list(ib)]

    def corr(self, a: str, b: str) -> float | None:
        """None means *unknown* (missing or non-comparable PnL), never 'uncorrelated'."""
        key = (a, b) if a < b else (b, a)
        if key not in self._corr:
            self._corr[key] = self._compute(*key)
        return self._corr[key]

    def _compute(self, a: str, b: str) -> float | None:
        pair = self._aligned(a, b)
        if pair is None:
            return None
        x, y = pair[0][-CORR_WINDOW:], pair[1][-CORR_WINDOW:]
        if len(x) < MIN_OVERLAP or x.std() == 0 or y.std() == 0:
            return None
        return float(np.corrcoef(x, y)[0, 1])

    def yearly_sharpe(self, aid: str) -> dict[str, float]:
        r, dates = self.daily(aid), self.dates(aid)
        if r is None or not dates:
            return {}
        years = np.array([d[:4] for d in dates[1:]])
        out = {}
        for y in sorted(set(years)):
            v = r[years == y]
            if len(v) >= 100 and v.std() > 0:
                out[str(y)] = round(float(v.mean() / v.std() * math.sqrt(252)), 2)
        return out

    def last_year_sharpe(self, aid: str) -> float | None:
        """Platform Test Sharpe when present, otherwise the last calendar year from PnL."""
        t = self.db["alphas"][aid].get("test_sharpe")
        if t is not None:
            return t
        ys = self.yearly_sharpe(aid)
        return ys[max(ys)] if ys else None


# --------------------------------------------------------------------------- stockpile
def _region(alpha: dict[str, Any]) -> str:
    return str((alpha.get("settings") or {}).get("region") or "USA")


def active_ids(db: dict[str, Any], region: str | None = None) -> list[str]:
    return [
        k for k, a in db["alphas"].items()
        if a.get("status") == "ACTIVE" and (region is None or _region(a) == region)
    ]


def corr_state(aid: str, db: dict[str, Any], ret: Returns, rules: dict[str, Any]) -> tuple[str, list[tuple[str, float]]]:
    """How an unsubmitted alpha stands against ACTIVE ones in the same region.

    Delay does not separate the pools: the platform reported 0.9972 between a delay=0 alpha and
    its already ACTIVE delay=1 twin.

    clean   every correlation < 0.7
    exempt  some >= 0.7 but its Sharpe is >= 1.1x each of those
    locked  cannot pass SELF_CORRELATION any more
    unknown PnL missing, so nothing can be claimed
    """
    me = db["alphas"][aid]
    hits: list[tuple[str, float]] = []
    for other in active_ids(db, _region(me)):
        if other == aid:
            continue
        c = ret.corr(aid, other)
        if c is None:
            return "unknown", []
        if c >= rules["max_corr_active"]:
            hits.append((other, c))
    hits.sort(key=lambda x: -x[1])
    if not hits:
        return "clean", hits
    ratio = rules["sharpe_exemption_ratio"]
    ok = all((me.get("sharpe") or 0) >= ratio * (db["alphas"][o].get("sharpe") or 0) for o, _ in hits)
    return ("exempt" if ok else "locked"), hits


@dataclass
class Cluster:
    main: str
    state: str
    last_year: float | None
    weak: bool
    backups: list[str] = field(default_factory=list)


@dataclass
class Stockpile:
    clusters: list[Cluster]
    rejected: dict[str, list[str]]  # reason -> ids
    raw_count: int

    @property
    def mains(self) -> list[str]:
        return [c.main for c in self.clusters]

    @property
    def strong(self) -> list[Cluster]:
        return [c for c in self.clusters if not c.weak]


def build_stockpile(db: dict[str, Any], ret: Returns, rules: dict[str, Any]) -> Stockpile:
    """Count ammo by independent signal, not by number of parameter variants."""
    need = GRADE_RANK[rules["min_grade"]]
    pool = [k for k, a in db["alphas"].items() if a.get("status") != "ACTIVE" and grade_rank(a) >= need]
    rejected: dict[str, list[str]] = defaultdict(list)
    usable: list[tuple[str, str, float | None, bool]] = []
    for k in pool:
        fails = failed_checks(db["alphas"][k])
        if fails is None:
            rejected["no_check_data"].append(k)
            continue
        if fails:
            rejected["check_fail"].append(k)
            continue
        state, _ = corr_state(k, db, ret, rules)
        if state in ("locked", "unknown"):
            rejected[state].append(k)
            continue
        ly = ret.last_year_sharpe(k)
        weak = ly is None or ly < rules["min_last_year_sharpe"]
        usable.append((k, state, ly, weak))

    # The last-year figure is only a pass/fail floor here; ranking uses full-period Sharpe.
    usable.sort(key=lambda t: (t[3], -(db["alphas"][t[0]].get("sharpe") or 0)))
    clusters: list[Cluster] = []
    for k, state, ly, weak in usable:
        home = next(
            (
                c for c in clusters
                if _region(db["alphas"][c.main]) == _region(db["alphas"][k])
                and (ret.corr(k, c.main) or 0) >= rules["max_corr_active"]
            ),
            None,
        )
        if home:
            home.backups.append(k)
        else:
            clusters.append(Cluster(main=k, state=state, last_year=ly, weak=weak))
    return Stockpile(clusters=clusters, rejected=dict(rejected), raw_count=len(pool))


# --------------------------------------------------------------------------- gate
def siblings(aid: str, db: dict[str, Any]) -> list[str]:
    """Parameter neighbours: same expression with other numbers and/or other settings."""
    me = db["alphas"][aid]
    key, delay = family_key(me.get("expression") or ""), (me.get("settings") or {}).get("delay")
    return [
        k for k, a in db["alphas"].items()
        if k != aid
        and (a.get("settings") or {}).get("delay") == delay
        and family_key(a.get("expression") or "") == key
    ]


@dataclass
class Verdict:
    alpha_id: str
    blocks: list[str] = field(default_factory=list)
    warns: list[str] = field(default_factory=list)
    infos: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocks


def gate(aid: str, db: dict[str, Any], ret: Returns, rules: dict[str, Any], stock: Stockpile) -> Verdict:
    a, v = db["alphas"][aid], Verdict(aid)
    if a.get("status") == "ACTIVE":
        v.infos.append("已经是 ACTIVE，不需要再检查")
        return v

    fails = failed_checks(a)
    if fails is None:
        v.blocks.append("没有平台检查项数据，先联网同步")
    elif fails:
        detail = "、".join(f"{n}（{a['checks'][n][1]} / 门槛 {a['checks'][n][2]}）" for n in fails)
        v.blocks.append(f"平台检查项没过：{detail}")

    if grade_rank(a) < GRADE_RANK[rules["min_grade"]]:
        v.blocks.append(f"等级 {a.get('grade')} 低于门槛 {rules['min_grade']}")

    state, hits = corr_state(aid, db, ret, rules)
    names = "、".join(f"{o} {c:.2f}" for o, c in hits[:4])
    if state == "unknown":
        v.blocks.append("缺少 PnL，算不出与 ACTIVE 的相关")
    elif state == "locked":
        v.blocks.append(f"与 ACTIVE 相关超过 {rules['max_corr_active']}，Sharpe 也没高出 10%：{names}")
    elif state == "exempt":
        v.warns.append(f"与 ACTIVE 高相关（{names}），只能靠 Sharpe 高出 10% 的例外通过")
    else:
        cs = [(o, ret.corr(aid, o)) for o in active_ids(db, _region(a))]
        if cs:
            top = max(cs, key=lambda x: x[1])
            text = f"与 ACTIVE 最高相关 {top[1]:.2f}（{top[0]}）"
            (v.warns if top[1] >= rules["warn_corr_active"] else v.infos).append(text)

    ly, floor = ret.last_year_sharpe(aid), rules["min_last_year_sharpe"]
    if ly is None:
        v.blocks.append("没有最近一年 Sharpe")
    elif ly < floor:
        v.blocks.append(f"最近一年 Sharpe {ly:.2f} 低于下限 {floor}")
    else:
        v.infos.append(f"最近一年 Sharpe {ly:.2f}")

    ys = ret.yearly_sharpe(aid)
    if ys:
        pos = sum(x > 0 for x in ys.values())
        text = f"{pos}/{len(ys)} 年为正（" + "，".join(f"{y} {s:+.2f}" for y, s in ys.items()) + "）"
        (v.infos if pos >= min(rules["min_positive_years"], len(ys)) else v.blocks).append(text)

    # Would submitting this one damage ammo worth more than it?
    for c in stock.clusters:
        if c.main == aid:
            continue
        r = ret.corr(aid, c.main)
        if r is None or r < rules["max_corr_stockpile"]:
            continue
        same = aid in c.backups
        weaker = (a.get("sharpe") or 0) < (db["alphas"][c.main].get("sharpe") or 0)
        text = f"与弹药 {c.main} 相关 {r:.2f}"
        if same and weaker:
            v.blocks.append(f"{text}，同一个信号里它只是备选，应该交主力")
        elif weaker and not c.weak:
            v.blocks.append(f"{text}，会占掉更强弹药的相关额度")
        else:
            v.warns.append(f"{text}，提交后会占用这份弹药的额度")

    sib = siblings(aid, db)
    sh = [db["alphas"][k].get("sharpe") for k in sib if db["alphas"][k].get("sharpe") is not None]
    if len(sh) < rules["min_siblings"]:
        v.warns.append(f"只有 {len(sh)} 个相邻参数对照，看不出是不是碰巧")
    else:
        med = float(np.median(sh))
        text = f"{len(sh)} 个相邻参数的 Sharpe 中位数 {med:.2f}（自己 {a.get('sharpe')}）"
        ok = med >= rules["min_sibling_sharpe_ratio"] * (a.get("sharpe") or 0)
        (v.infos if ok else v.warns).append(text if ok else text + "，参数一动就掉")
    return v
