#!/usr/bin/env python3
"""The one batch simulation runner. Never submits.

    ./run_batch_sim.py config/batches/<round>.json              run (or resume) a round
    ./run_batch_sim.py config/batches/<round>.json --dry-run    validate and preview only
    ./run_batch_sim.py config/batches/<round>.json --reveal-test   show the held-out year

Spec format:
    {"name": "...", "hypothesis_zh": "...", "settings": {...shared...},
     "items": [{"id": "A1", "change_zh": "...", "expression": "...", "settings": {...}}]}

- Anything already simulated (same expression and settings) is reused, not run again.
- Progress is saved after every step to logs/batches/<round>.json, so an interrupted round
  resumes instead of paying for the same simulation twice.
- The Test-year Sharpe is hidden on purpose: pick parameters on Train and on whether the
  neighbours hold up, then look at Test once at the end.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
from wqlib.bootstrap import ensure_venv  # noqa: E402

ensure_venv()
from wqlib import core  # noqa: E402

RESULTS_DIR = ROOT / "logs" / "batches"
BASE_SETTINGS = {
    "instrumentType": "EQUITY", "region": "USA", "universe": "TOP3000", "delay": 1, "decay": 4,
    "neutralization": "INDUSTRY", "truncation": 0.08, "pasteurization": "ON", "unitHandling": "VERIFY",
    "nanHandling": "ON", "language": "FASTEXPR", "testPeriod": "P1Y", "visualization": False,
}
WORKERS = 2  # platform limit is shared with the daily Streak job, so leave room for it
SOFT_LIMIT = 8


def load_spec(path: Path) -> dict:
    spec = json.loads(path.read_text(encoding="utf-8"))
    ids = [i.get("id") for i in spec.get("items") or []]
    if not ids or None in ids or len(set(ids)) != len(ids):
        raise ValueError("items 不能为空，且每条都要有不重复的 id")
    for it in spec["items"]:
        if not core.normalized_expr(it.get("expression") or ""):
            raise ValueError(f"{it['id']} 没有表达式")
        it["settings"] = {**BASE_SETTINGS, **(spec.get("settings") or {}), **(it.get("settings") or {})}
    return spec


class Progress:
    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def update(self, item: dict, **kw) -> None:
        with self.lock:
            rec = self.data.setdefault(item["id"], {})
            rec.update(kw)
            core.atomic_write_text(self.path, json.dumps(self.data, ensure_ascii=False, indent=1))

    def get(self, item: dict) -> dict:
        """Saved state, ignored if the item was edited since."""
        rec = self.data.get(item["id"]) or {}
        return rec if rec.get("key") == list(core.sim_key(item["expression"], item["settings"])) else {}


def run_item(item: dict, brain, known: dict, progress: Progress) -> str:
    key = core.sim_key(item["expression"], item["settings"])
    rec = progress.get(item)
    if rec.get("alpha_id"):
        return rec["alpha_id"]
    if key in known:
        progress.update(item, key=list(key), alpha_id=known[key], reused=True, error=None, location=None)
        return known[key]
    location = rec.get("location")
    if not location:
        location = brain.start_simulation(item["expression"], item["settings"])
        progress.update(item, key=list(key), location=location, error=None)
    try:
        aid = brain.wait_simulation(location)
    except TimeoutError:
        raise  # keep the location so the next run picks it up
    except Exception:
        progress.update(item, location=None)
        raise
    progress.update(item, alpha_id=aid, location=None, error=None)
    return aid


def show(item, aid, db, ret, rules, stock, reveal) -> None:
    a = db["alphas"][aid]
    fails = core.failed_checks(a)
    status = "全过" if fails == [] else "没过 " + "，".join(
        f"{n} {a['checks'][n][1]}/{a['checks'][n][2]}" if a["checks"][n][1] is not None else n for n in fails or ["无检查数据"]
    )
    margin = f"{a['margin'] * 1e4:.1f}bps" if a.get("margin") is not None else "-"
    print(f"\n[{item['id']}] {item.get('change_zh', '')}  →  {aid}  {a.get('grade')}")
    print(f"   Train {a.get('train_sharpe')}  Fitness {a.get('fitness')}  TO {a.get('turnover')}  Margin {margin}  DD {a.get('drawdown')}")
    print(f"   检查项：{status}")
    cs = [(o, ret.corr(aid, o)) for o in core.active_ids(db) if o != aid]
    cs = sorted(((o, c) for o, c in cs if c is not None), key=lambda x: -x[1])
    ms = sorted(((m, c) for m in stock.mains if m != aid and (c := ret.corr(aid, m)) is not None), key=lambda x: -x[1])
    print(
        "   最高相关："
        + (f"ACTIVE {cs[0][0]} {cs[0][1]:.2f}" if cs else "ACTIVE 未知")
        + (f"，弹药 {ms[0][0]} {ms[0][1]:.2f}" if ms else "")
    )
    if reveal:
        print(f"   Test {ret.last_year_sharpe(aid)}  全期 Sharpe {a.get('sharpe')}  逐年 " + "，".join(f"{y} {s:+.2f}" for y, s in ret.yearly_sharpe(aid).items()))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reveal-test", action="store_true")
    ap.add_argument("--no-sync", action="store_true", help="skip ./run_evolve_skill.py afterwards")
    args = ap.parse_args()

    spec = load_spec(args.spec)
    items, db = spec["items"], core.load_db()
    known = {core.sim_key(a.get("expression") or "", a.get("settings") or {}): k for k, a in db["alphas"].items()}
    progress = Progress(RESULTS_DIR / f"{args.spec.stem}.json")
    fresh = [i for i in items if not progress.get(i).get("alpha_id") and core.sim_key(i["expression"], i["settings"]) not in known]
    print(f"{spec.get('name', args.spec.stem)}：{len(items)} 条，需要新跑 {len(fresh)} 条，其余直接复用")
    if spec.get("hypothesis_zh"):
        print(f"假设：{spec['hypothesis_zh']}")
    if len(fresh) > SOFT_LIMIT:
        print(f"⚠️  一轮超过 {SOFT_LIMIT} 条：试得越多，碰巧好看的越多，建议拆开。")
    active = {core.family_key(db["alphas"][k].get("expression") or ""): k for k in core.active_ids(db)}
    for i in fresh:
        twin = active.get(core.family_key(i["expression"]))
        if twin:
            print(f"⚠️  {i['id']} 和已上线的 {twin} 是同一个公式结构，相关性多半过不了（换 delay 也算同一个池子）")
    if args.dry_run:
        for i in items:
            s = i["settings"]
            mark = "新跑" if i in fresh else "复用"
            print(f"  [{mark}] {i['id']} {s['region']}/{s['universe']}/D{s['delay']}/{s['neutralization']}/decay {s['decay']}  {core.flat_expr(i['expression'], 140)}")
        return 0

    from wqlib.api import Brain, snapshot

    brain = Brain()

    def work(item):
        try:
            aid = run_item(item, brain, known, progress)
            if aid not in db["alphas"] or not db["alphas"][aid].get("cal"):
                rec = snapshot(brain.alpha(aid))
                core.attach_pnl(db, rec, brain.pnl(aid))
                db["alphas"][aid] = rec
            print(f"  完成 {item['id']} {aid}", flush=True)
            return aid
        except Exception as exc:
            progress.update(item, error=str(exc)[:300])
            print(f"  失败 {item['id']}：{exc}", flush=True)
            return None

    with ThreadPoolExecutor(WORKERS) as ex:
        done = list(ex.map(work, items))

    ret, rules = core.Returns(db), core.load_rules()
    stock = core.build_stockpile(db, ret, rules)
    for item, aid in zip(items, done):
        if aid:
            show(item, aid, db, ret, rules, stock, args.reveal_test)
    trains = [db["alphas"][a].get("train_sharpe") for a in done if a]
    trains = sorted(t for t in trains if t is not None)
    if trains:
        print(f"\n这一轮 Train Sharpe：最低 {trains[0]}，中位数 {trains[len(trains) // 2]}，最高 {trains[-1]}")
    if not args.reveal_test:
        print("Test 已隐藏。参数定下来以后，再用 --reveal-test 看一次。")
    failed = sum(a is None for a in done)
    if failed:
        print(f"{failed} 条没跑完，重跑同一条命令会接着跑。")
    if fresh and not args.no_sync:
        subprocess.run([sys.executable, str(ROOT / "run_evolve_skill.py")], cwd=ROOT, stdout=subprocess.DEVNULL, check=False)
        print("已同步 alpha_db、研究日志和驾驶舱。")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
