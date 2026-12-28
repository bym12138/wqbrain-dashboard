#!/usr/bin/env python3
"""Pre-submission gate and stockpile report. It never submits anything.

    ./check_submission.py <alpha_id> [<alpha_id> ...]   full check against live platform data
    ./check_submission.py --stockpile                   ammo counted by independent signal
    ./check_submission.py --offline <alpha_id>          local alpha_db.json only

Thresholds live in config/submission_rules.json.
Exit code: 0 = every alpha passes and no hold is active, 1 = do not submit, 2 = error.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
from wqlib.bootstrap import ensure_venv  # noqa: E402

ensure_venv()
from wqlib import core  # noqa: E402

REASONS = {
    "check_fail": "平台检查项没过",
    "locked": "已被 ACTIVE 锁死",
    "unknown": "缺 PnL，无法判断",
    "no_check_data": "缺检查项数据",
}


def refresh(db, ids):
    """Pull current ACTIVE list and the requested alphas (in memory only)."""
    from wqlib.api import Brain, snapshot

    brain = Brain()
    act = brain.get_json("/users/self/alphas", params={"status": "ACTIVE", "limit": 100})
    if int(act.get("count") or 0) > 100:
        raise RuntimeError("ACTIVE 超过 100 条，请先运行 ./run_evolve_skill.py 并改用 --offline")
    details = brain.parallel(brain.alpha, ids)
    for aid, d in zip(ids, details):
        if isinstance(d, Exception):
            raise RuntimeError(f"读取 {aid} 失败：{d}")
    for a in [*act["results"], *details]:
        db["alphas"][a["id"]] = {**db["alphas"].get(a["id"], {}), **snapshot(a)}
    need = [a["id"] for a in [*act["results"], *details] if not db["alphas"][a["id"]].get("cal")]
    for aid, series in zip(need, brain.parallel(brain.pnl, need)):
        if not isinstance(series, Exception):
            core.attach_pnl(db, db["alphas"][aid], series)
    return brain


def platform_corr(verdict, brain, db, ret, rules, result):
    """The platform's own number wins over the local estimate."""
    aid = verdict.alpha_id
    if isinstance(result, Exception):
        verdict.warns.append(f"平台自相关没取到（{result}），以上相关性是本地计算")
        return
    top, rows = result
    if top is None:
        verdict.infos.append("平台自相关：没有可比对象")
        return
    me = db["alphas"][aid].get("sharpe") or 0
    bad = [
        (o, c) for o, c in rows
        if c >= rules["max_corr_active"]
        and me < rules["sharpe_exemption_ratio"] * (db["alphas"].get(o, {}).get("sharpe") or float("inf"))
    ]
    text = f"平台自相关最高 {top:.4f}"
    if bad:
        verdict.blocks.append(f"{text}，过不了：" + "、".join(f"{o} {c:.2f}" for o, c in bad[:4]))
    else:
        verdict.infos.append(text)
    for o, c in rows:
        local = ret.corr(aid, o) if o in db["alphas"] else None
        if local is not None and abs(local - c) > 0.05:
            verdict.warns.append(f"与 {o} 的本地相关 {local:.2f} 和平台 {c:.2f} 对不上，请先同步")
            break


def print_stockpile(db, ret, rules, stock):
    print(f"弹药 {stock.raw_count} 颗 → 独立信号 {len(stock.clusters)} 个，其中最近一年也达标 {len(stock.strong)} 个")
    for reason, ids in stock.rejected.items():
        print(f"  剔除 {len(ids)} 颗：{REASONS.get(reason, reason)}")
    for i, c in enumerate(stock.clusters, 1):
        a = db["alphas"][c.main]
        ly = f"{c.last_year:.2f}" if c.last_year is not None else "未知"
        tag = "最近一年偏弱" if c.weak else "过线"
        how = "要靠 Sharpe 高 10% 的例外" if c.state == "exempt" else "相关性干净"
        print(f"\n{i}. [{tag}] 主力 {c.main}  {a['grade']}  Sharpe {a['sharpe']} / Fitness {a['fitness']} / 最近一年 {ly}  ({how})")
        backup = next((b for b in c.backups), None)
        if backup:
            print(f"   备选 {backup}  Sharpe {db['alphas'][backup]['sharpe']}（同信号还有 {len(c.backups) - 1} 个变体，不另计数）")
        print(f"   {core.flat_expr(a['expression'], 150)}")


def print_order(ids, db, ret, rules):
    pairs = [(a, b, ret.corr(a, b)) for i, a in enumerate(ids) for b in ids[i + 1:]]
    for a, b, c in pairs:
        if c is None or c < rules["warn_corr_active"]:
            continue
        lo, hi = sorted((a, b), key=lambda k: db["alphas"][k].get("sharpe") or 0)
        s_lo, s_hi = db["alphas"][lo]["sharpe"], db["alphas"][hi]["sharpe"]
        if s_hi >= rules["sharpe_exemption_ratio"] * s_lo:
            print(f"\n{a} 和 {b} 相关 {c:.2f}：两个都要交的话，先 {lo}（{s_lo}）再 {hi}（{s_hi}）")
        elif c >= rules["max_corr_active"]:
            print(f"\n{a} 和 {b} 相关 {c:.2f}，Sharpe 差距不到 10%：只能二选一")
        else:
            print(f"\n{a} 和 {b} 相关 {c:.2f}，接近上限：先交 {lo}，确认上线后再交 {hi}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--stockpile", action="store_true")
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()
    if not args.ids and not args.stockpile:
        ap.error("给出 alpha id，或者用 --stockpile")

    db, rules, brain = core.load_db(), core.load_rules(), None
    ids = list(dict.fromkeys(args.ids))
    if ids and not args.offline:
        brain = refresh(db, ids)
    missing = [i for i in ids if i not in db["alphas"]]
    if missing:
        print(f"本地没有 {', '.join(missing)}，请去掉 --offline 或先同步", file=sys.stderr)
        return 2

    ret = core.Returns(db)
    stock = core.build_stockpile(db, ret, rules)
    if args.stockpile:
        print_stockpile(db, ret, rules, stock)
        if not ids:
            return 0

    verdicts = [core.gate(i, db, ret, rules, stock) for i in ids]
    if brain:
        todo = [v for v in verdicts if db["alphas"][v.alpha_id].get("status") != "ACTIVE"]
        for v, res in zip(todo, brain.parallel(brain.self_correlation, [v.alpha_id for v in todo])):
            platform_corr(v, brain, db, ret, rules, res)

    for v in verdicts:
        a = db["alphas"][v.alpha_id]
        print(f"\n{'✅ 通过' if v.ok else '⛔ 不建议提交'}  {v.alpha_id}  {a.get('grade')}  Sharpe {a.get('sharpe')} / Fitness {a.get('fitness')}")
        print(f"   https://platform.worldquantbrain.com/alpha/{v.alpha_id}")
        for mark, rows in (("⛔", v.blocks), ("⚠️ ", v.warns), ("· ", v.infos)):
            for t in rows:
                print(f"   {mark} {t}")
    print_order([v.alpha_id for v in verdicts if v.ok], db, ret, rules)

    hold = rules["hold"]
    if hold.get("enabled"):
        print(f"\n⏸  当前是暂停提交状态：{hold['reason_zh']}")
    print("\n这个脚本只做检查，提交要由你在网页上确认。")
    return 0 if all(v.ok for v in verdicts) and not hold.get("enabled") else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"检查没有完成：{exc}", file=sys.stderr)
        sys.exit(2)
