"""Sync every BRAIN alpha into alpha_db.json and log what changed.

Run it through `./run_evolve_skill.py` from the workspace root (it handles credentials,
logging, the dashboard rebuild and the backup).

What goes where:
- alpha_db.json               all metrics, check results and PnL (private, gitignored)
- config/research_journal.md  one dated entry per sync, with alpha IDs (private, gitignored)
- SKILL.md                    never touched here. Only distilled, ID-free rules belong there,
                              and those are written by hand.

Without --apply nothing is written.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(PROJECT_ROOT))

from wqlib import core  # noqa: E402
from wqlib.api import Brain, snapshot  # noqa: E402

JOURNAL_HEADER = """# 研究日志（私有，不进 git）

> `./run_evolve_skill.py` 自动追加，含个人 Alpha ID。通用规律请人工提炼后写进 `SKILL.md`，不要把这里的内容原样搬过去。
"""


def sync_db(brain: Brain, db: dict[str, Any], live: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, Any]], dict[str, int]]:
    """Update `db` in memory. Returns (new ids, status/grade changes, counters)."""
    alphas = db["alphas"]
    new_ids: list[str] = []
    changes: list[dict[str, Any]] = []
    stats: Counter[str] = Counter()

    for raw in live:
        aid, snap = raw["id"], snapshot(raw)
        old = alphas.get(aid)
        if old is None:
            alphas[aid] = {**snap, "pnl": []}
            new_ids.append(aid)
            continue
        grade_changed = old.get("grade") not in (None, snap["grade"])  # None = never recorded before
        if old.get("status") != snap["status"] or grade_changed:
            changes.append({"id": aid, "old": (old.get("status"), old.get("grade")), "new": (snap["status"], snap["grade"])})
        if not old.get("checks") and snap["checks"]:
            stats["checks_backfilled"] += 1
        alphas[aid] = {**old, **snap}

    # Corruption guard. The curve's last point and the reported total legitimately differ by up to
    # ~1% of book size (measured over 493 alphas), so only a clearly larger gap means bad data.
    final = {a["id"]: (a.get("is") or {}).get("pnl") for a in live}
    slack = {a["id"]: 0.02 * ((a.get("is") or {}).get("bookSize") or 2e7) for a in live}
    todo: list[str] = []
    legacy: defaultdict[tuple, list[str]] = defaultdict(list)
    for aid in final:
        a = alphas[aid]
        pnl = a.get("pnl") or []
        if not pnl or (final[aid] is not None and abs(pnl[-1] - final[aid]) > slack[aid]):
            if a.get("sharpe") is not None:
                todo.append(aid)
        elif not a.get("cal"):
            s = a.get("settings") or {}
            legacy[(s.get("region"), s.get("delay"), s.get("startDate"), s.get("endDate"), len(pnl))].append(aid)

    # Records saved before dates were kept: one download per identical setup recovers the calendar.
    for ids in legacy.values():
        series = brain.pnl(ids[0])
        if [v for _, v in series] == alphas[ids[0]]["pnl"]:
            core.attach_pnl(db, alphas[ids[0]], series)
            for aid in ids[1:]:
                alphas[aid]["cal"] = alphas[ids[0]]["cal"]
            stats["calendars_restored"] += len(ids)
        else:
            todo.extend(ids)

    for aid, res in zip(todo, brain.parallel(brain.pnl, todo)):
        if isinstance(res, Exception) or not res:
            stats["pnl_failed"] += 1
            print(f"  PnL 获取失败 {aid}: {res}", flush=True)
        else:
            core.attach_pnl(db, alphas[aid], res)
            stats["pnl_fetched"] += 1
    return new_ids, changes, dict(stats)


def _line(aid: str, a: dict[str, Any], ret: core.Returns, db: dict[str, Any]) -> list[str]:
    margin = a.get("margin")
    s = a.get("settings") or {}
    corrs = sorted(
        ((o, c) for o in core.active_ids(db) if o != aid and (c := ret.corr(aid, o)) is not None), key=lambda x: -x[1]
    )
    corr_txt = "，".join(f"{o} {c:+.2f}" for o, c in corrs[:3]) or "未知（缺 PnL）"
    ly = ret.last_year_sharpe(aid)
    return [
        f"- **{aid}**（{a.get('grade')}，{s.get('region')}/{s.get('universe')}/D{s.get('delay')}/{s.get('neutralization')}/decay {s.get('decay')}）："
        f"Sharpe {a.get('sharpe')}，Train {a.get('train_sharpe')}，最近一年 {ly if ly is not None else '未知'}，"
        f"Fitness {a.get('fitness')}，TO {a.get('turnover')}，Margin {margin * 1e4:.1f}bps，DD {a.get('drawdown')}"
        if margin is not None
        else f"- **{aid}**：没有指标（模拟失败或数据缺失）",
        f"  - 与 ACTIVE 相关：{corr_txt}",
        f"  - 表达式：`{core.flat_expr(a.get('expression') or '', 400)}`",
    ]


def build_entry(db: dict[str, Any], new_ids: list[str], changes: list[dict[str, Any]]) -> str:
    if not new_ids and not changes:
        return ""
    alphas, ret, rules = db["alphas"], core.Returns(db), core.load_rules()
    stock = core.build_stockpile(db, ret, rules)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out = [
        f"### {now}",
        "",
        f"- 累计 {len(alphas)} 条，ACTIVE {len(core.active_ids(db))} 条；弹药 {stock.raw_count} 颗 → "
        f"独立信号 {len(stock.clusters)} 个，其中最近一年也达标 {len(stock.strong)} 个",
    ]
    for c in changes:
        out.append(f"- 状态变化 **{c['id']}**：{c['old'][0]}/{c['old'][1]} → {c['new'][0]}/{c['new'][1]}")

    by_ds: defaultdict[str, list[str]] = defaultdict(list)
    for aid in new_ids:
        by_ds["+".join(core.datasets_of(alphas[aid]["expression"])) or "未识别"].append(aid)
    for ds, ids in sorted(by_ds.items(), key=lambda x: -len(x[1])):
        passed = [k for k in ids if core.failed_checks(alphas[k]) == []]
        reasons = Counter(r for k in ids for r in core.failed_checks(alphas[k]) or [])
        why = "，".join(f"{n} {c}" for n, c in reasons.most_common(4)) or "无"
        out += ["", f"**`{ds}`**：新增 {len(ids)} 条，检查全过 {len(passed)} 条；没过的原因：{why}"]
        show = sorted(passed, key=lambda k: -(alphas[k]["sharpe"] or 0))
        if not show:
            out.append("- 全部没过，下面只记最接近的 2 条")
            show = sorted(ids, key=lambda k: -abs(alphas[k]["sharpe"] or 0))[:2]
        for k in show:
            out += _line(k, alphas[k], ret, db)
    return "\n".join(out) + "\n\n---\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write alpha_db.json and the journal")
    args = ap.parse_args()

    brain = Brain()
    print("auth ok", flush=True)
    db = core.load_db()
    before = len(db["alphas"])
    live = brain.all_alphas()
    print(f"平台 {len(live)} 条，本地 {before} 条", flush=True)

    new_ids, changes, stats = sync_db(brain, db, live)
    print(f"新增 {len(new_ids)}，状态变化 {len(changes)}，其他：{stats or '无'}", flush=True)
    entry = build_entry(db, new_ids, changes)
    if entry:
        print("\n" + entry)
    if not args.apply:
        print("预览模式：没有写入任何文件。")
        return 0

    db["last_update"] = datetime.now(timezone.utc).isoformat()
    core.save_db(db)
    if entry:
        old = core.JOURNAL_PATH.read_text(encoding="utf-8") if core.JOURNAL_PATH.exists() else JOURNAL_HEADER
        core.atomic_write_text(core.JOURNAL_PATH, old.rstrip() + "\n\n" + entry)
        print(f"已写入 {core.JOURNAL_PATH}")
    print(f"alpha_db.json 已更新：{len(db['alphas'])} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
