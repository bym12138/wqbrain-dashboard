#!/usr/bin/env python3
"""Generate the standalone offline WorldQuant BRAIN Alpha Research Dashboard HTML.

Reads local research assets:
- `.agents/skills/wq-alpha-research/alpha_db.json` (tracked alphas, metrics, PnL)
- `.agents/skills/wq-alpha-research/references/wq_usa_top3000_delay1_data_fields.json` (4,367 fields)
- `.agents/skills/wq-alpha-research/SKILL.md` (templates, diagnosis table, rules)
- `config/research_journal.md` (private dated research log)
- `config/submission_rules.json` (thresholds used to count the stockpile by independent signal)
- `config/option_research_queue.json` & `logs/quick_sim_state.json` (daily queue & ET streak)
- `config/alpha_notes.json` (optional curated/personal Chinese notes merged with browser localStorage)

Outputs:
- `dashboard/index.html` (gitignored, single-file, zero external CDN dependencies,
  warm oat-cream light theme + soft warm-charcoal dark mode toggle).

Usage:
    ./build_dashboard.py
    ./build_dashboard.py --merge-notes ~/Downloads/alpha_notes_export.json
    ./build_dashboard.py --output dashboard/index.html --open
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import webbrowser
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))
from wqlib.bootstrap import ensure_venv  # noqa: E402

if __name__ == "__main__":
    ensure_venv()
from wqlib import core  # noqa: E402

SKILL_DIR = PROJECT_ROOT / ".agents" / "skills" / "wq-alpha-research"
JOURNAL_PATH = PROJECT_ROOT / "config" / "research_journal.md"
ALPHA_DB_PATH = SKILL_DIR / "alpha_db.json"
FIELDS_PATH = SKILL_DIR / "references" / "wq_usa_top3000_delay1_data_fields.json"
SKILL_MD_PATH = SKILL_DIR / "SKILL.md"
QUEUE_PATH = PROJECT_ROOT / "config" / "option_research_queue.json"
STATE_PATH = PROJECT_ROOT / "logs" / "quick_sim_state.json"
NOTES_PATH = PROJECT_ROOT / "config" / "alpha_notes.json"
PLAYBOOKS_PATH = PROJECT_ROOT / "config" / "mining_playbooks.json"
GLOSSARY_PATH = PROJECT_ROOT / "config" / "dashboard_glossary.json"
FIELD_DESC_ZH_PATH = PROJECT_ROOT / "config" / "field_desc_zh.json"
DEFAULT_OUTPUT = PROJECT_ROOT / "dashboard" / "index.html"

ET_TZ = ZoneInfo("America/New_York")
BJT_TZ = ZoneInfo("Asia/Shanghai")


# ---------------------------------------------------------------------------
# Reference Knowledge (Pyramids & Operators)
# ---------------------------------------------------------------------------
PYRAMID_USA_D1: dict[str, dict[str, Any]] = {
    "option": {"name": "Option", "zh": "期权", "multiplier": 1.3},
    "model": {"name": "Model", "zh": "模型", "multiplier": 1.3},
    "news": {"name": "News", "zh": "新闻", "multiplier": 1.2},
    "analyst": {"name": "Analyst", "zh": "分析师", "multiplier": 1.2},
    "fundamental": {"name": "Fundamental", "zh": "基本面", "multiplier": 1.1},
    "pv": {"name": "Price Volume", "zh": "量价", "multiplier": 1.1},
    "socialmedia": {"name": "Social Media", "zh": "社媒情绪", "multiplier": 1.1},
}

DATASET_META_ZH: dict[str, dict[str, str]] = {
    "pv1": {"zh": "股票每日量价数据（开收盘价/涨跌幅/成交量）", "cat": "pv"},
    "pv13": {"zh": "股票关联关系与同业分组", "cat": "pv"},
    "univ1": {"zh": "股票池成分股筛选标记", "cat": "pv"},
    "analyst4": {"zh": "华尔街卖方分析师预期与会计口径", "cat": "analyst"},
    "fundamental6": {"zh": "公司财报（按当时真实披露时间回溯）", "cat": "fundamental"},
    "fundamental2": {"zh": "财报附注细节（股权激励/递延税/租赁）", "cat": "fundamental"},
    "option8": {"zh": "期权隐含波动率（市场对涨跌恐慌的预期）", "cat": "option"},
    "option9": {"zh": "期权持仓比、打平价与远期定价", "cat": "option"},
    "model51": {"zh": "个股风险拆解（跟大盘走还是走独立行情）", "cat": "model"},
    "model16": {"zh": "供应商成品风格打分（价值/质量等）", "cat": "model"},
    "news18": {"zh": "RavenPack 结构化新闻情绪得分", "cat": "news"},
    "news12": {"zh": "美股实时突发新闻与事件收益", "cat": "news"},
    "socialmedia12": {"zh": "社交媒体与财经资讯讨论热度", "cat": "socialmedia"},
    "socialmedia8": {"zh": "Twitter 社交情绪 S-Factor", "cat": "socialmedia"},
}

OPERATOR_DOCS: dict[str, dict[str, str]] = {
    "rank": {"cat": "横向对比", "desc": "每天把所有股票按大小排队打分（0 到 1）。不怕极端异常值，但会把“小胜”和“大胜”的幅度拉平。", "args": "x（要排队的信号）"},
    "zscore": {"cat": "横向对比", "desc": "算每只股票比今天平均水平高出几个标准差，保留真实的强弱落差；配合去极值（winsorize）常能拉高 Fitness。", "args": "x（要标准化的信号）"},
    "normalize": {"cat": "横向对比", "desc": "今天所有股票减去平均值（可选除以标准差），保留原始数值差距。", "args": "x（信号）"},
    "scale": {"cat": "横向对比", "desc": "把每天多头和空头押注的总仓位绝对值拉齐到标准规模（默认 1）。", "args": "x（信号）|scale（目标总仓位）"},
    "winsorize": {"cat": "横向对比", "desc": "去极值：把超出 N 倍标准差的离谱奇葩值拉回门槛线，既防单只股票暴雷、又保留正常股票的强弱差距。", "args": "x（信号）|std（几倍标准差外算极端值）"},
    "group_rank": {"cat": "同行对比", "desc": "只在同行业（或同板块）内部横向排队打分（0 到 1），只比谁在同行里更强，不被整个行业同涨同跌干扰。", "args": "x（信号）|group（分组：行业/板块）"},
    "group_zscore": {"cat": "同行对比", "desc": "在同行业组内做标准差标准化，比 group_rank 保留更多组内强弱差距。", "args": "x（信号）|group（分组：行业/板块）"},
    "group_neutralize": {"cat": "同行对比", "desc": "在同行业组内减去组平均分，消除整个行业的同涨同跌偏置。", "args": "x（信号）|group（分组：行业/板块）"},
    "group_backfill": {"cat": "同行对比", "desc": "用同行业平均分填补缺失值，适合覆盖率稀疏的财务/事件字段。", "args": "x（信号）|group（分组）|d（回看天数）"},
    "ts_backfill": {"cat": "时间处理", "desc": "向前回填补缺：今天没新数据时，自动沿用过去 N 天内最后一次有效值，解决财报/期权隔天缺数闪烁和无效换手。", "args": "x（要补缺的字段）|lookback（最多往回找几天）"},
    "ts_rank": {"cat": "时间处理", "desc": "自身历史分位：拿今天数值和自己过去 N 天比，看排在近期前百分之几，判断自己是在变好还是变差。", "args": "x（信号）|d（回看天数）"},
    "ts_zscore": {"cat": "时间处理", "desc": "算当前值比自己过去 N 天均值偏离了几个标准差，保留突变幅度但对缺数和跨财年跳变很敏感。", "args": "x（信号）|d（回看天数）"},
    "ts_mean": {"cat": "时间处理", "desc": "过去 N 天的移动平均值，用来平滑每天杂音、降低无谓换手。", "args": "x（信号）|d（回看天数）"},
    "ts_std_dev": {"cat": "时间处理", "desc": "过去 N 天的波动幅度（标准差），常作分母去缩放高波动股票，防止疯涨股主导仓位。", "args": "x（信号）|d（回看天数）"},
    "ts_delta": {"cat": "时间处理", "desc": "今天数值减去 N 天前数值，算绝对增量；注意不能直接用在美元金额上（会变大公司霸榜）。", "args": "x（信号）|d（和几天前比）"},
    "ts_sum": {"cat": "时间处理", "desc": "把过去 N 天的数值加总求和；注意用在新闻向量上时可能暗中混进新闻条数和市值大小。", "args": "x（信号）|d（回看天数）"},
    "ts_decay_linear": {"cat": "时间处理", "desc": "对过去 N 天做越近权重越大的加权平均，比普通均值更看重最近变化同时压低换手。", "args": "x（信号）|d（回看天数）"},
    "ts_corr": {"cat": "时间处理", "desc": "算两个序列在过去 N 天里的滚动相关系数（同涨同跌程度）。", "args": "x（序列 1）|y（序列 2）|d（回看天数）"},
    "hump": {"cat": "换手控制", "desc": "调仓死区刹车：仓位变动太小就忍住不交易。TOP3000 下必须从 0.0005–0.001 起步（设 0.01 会冻死换手）。", "args": "x（信号）|hump（调仓门槛）"},
    "trade_when": {"cat": "条件/合成", "desc": "只有触发条件才调仓，exit=-1 表示锁住旧仓位。只适合保质期长的基本面慢信号，短反转锁仓会过期。", "args": "trigger（何时调仓）|alpha（调仓时用的信号）|exit（何时平仓）"},
    "if_else": {"cat": "条件/合成", "desc": "按真假条件逐股选择分支 A 还是分支 B。", "args": "cond（条件）|a（条件为真时）|b（条件为假时）"},
    "add": {"cat": "条件/合成", "desc": "把多条信号相加；加 filter=true 会把缺数股当成 0 处理避免丢失股票（注意每路加之前要先零中心化）。", "args": "x|y"},
    "vec_avg": {"cat": "明细汇总", "desc": "对 VECTOR（单日多条明细）求平均值，把多条新闻或预测压成 1 个干净数字，不受条数多少干扰。", "args": "x（VECTOR 明细字段）"},
    "vec_sum": {"cat": "明细汇总", "desc": "对 VECTOR 求和；仅适合同方向单一科目，用在新闻或混杂科目上会混入市值偏置或正负抵消。", "args": "x（VECTOR 明细字段）"},
    "vec_stddev": {"cat": "明细汇总", "desc": "算 VECTOR 明细之间的离散度（分歧有多大）。", "args": "x（VECTOR 明细字段）"},
    "abs": {"cat": "数学变换", "desc": "取绝对值（正负都转成正数，用来衡量偏离或冲击大小）。", "args": "x"},
    "log": {"cat": "数学变换", "desc": "取自然对数：常把 log(a/b) 用来算无单位对称比率，既消规模偏差又避免 UNITS 警告。", "args": "x（要取对数的值）"},
    "signed_power": {"cat": "数学变换", "desc": "保留正负号不变做乘方（如平方或立方），把仓位从中间平庸股抽出来，重奖两端最强和最弱的尖子生。", "args": "x（信号）|y（几次方）"},
}

GROUP_TOKENS = {
    "market": "全市场整体一起比",
    "sector": "GICS 一级大板块（约 11 组，较宽）",
    "industry": "GICS 二级行业（约 60+ 组，适中）",
    "subindustry": "GICS 三级细分行业（约 150+ 组，最细）",
}

KEYWORDS = {"true", "false", "std", "filter", "hump", "driver", "dense", "constant"}


# ---------------------------------------------------------------------------
# FastExpr Tokenizer & Lightweight AST Step-by-Step Pipeline Analyzer
# ---------------------------------------------------------------------------
TOKEN_RE = re.compile(
    r"""
    (?P<SPACE>\s+)
    | (?P<NUMBER>\d+(?:\.\d+)?)
    | (?P<IDENT>[A-Za-z_][A-Za-z0-9_]*)
    | (?P<OP>==|!=|<=|>=|[+\-*/=<>(),;])
    | (?P<OTHER>.)
    """,
    re.VERBOSE,
)


def tokenize_fastexpr(expr: str) -> list[tuple[str, str]]:
    return [(m.lastgroup or "OTHER", m.group(0)) for m in TOKEN_RE.finditer(expr)]


class _ExprParser:
    def __init__(self, tokens: list[tuple[str, str]]):
        self.tokens = [(k, v) for k, v in tokens if k != "SPACE"]
        self.pos = 0

    def peek(self, offset: int = 0) -> tuple[str, str] | None:
        idx = self.pos + offset
        return self.tokens[idx] if 0 <= idx < len(self.tokens) else None

    def eat(self, expected: str | None = None) -> tuple[str, str]:
        tok = self.peek()
        if tok is None:
            raise ValueError("Unexpected EOF")
        if expected is not None and tok[1] != expected:
            raise ValueError(f"Expected {expected}, got {tok[1]}")
        self.pos += 1
        return tok

    def parse_program(self) -> list[dict[str, Any]]:
        stmts: list[dict[str, Any]] = []
        while self.peek() is not None:
            if self.peek()[1] == ";":
                self.eat(";")
                continue
            # Assignment: ident = expr
            if (
                self.peek()[0] == "IDENT"
                and self.peek(1) is not None
                and self.peek(1)[1] == "="
            ):
                var_name = self.eat()[1]
                self.eat("=")
                node = self.parse_cmp()
                stmts.append({"kind": "assign", "var": var_name, "expr": node})
            else:
                node = self.parse_cmp()
                stmts.append({"kind": "expr", "expr": node})
            if self.peek() is not None and self.peek()[1] == ";":
                self.eat(";")
        return stmts

    def parse_cmp(self) -> dict[str, Any]:
        node = self.parse_add()
        while self.peek() is not None and self.peek()[1] in (">", "<", ">=", "<=", "==", "!="):
            op = self.eat()[1]
            right = self.parse_add()
            node = {"kind": "binop", "op": op, "left": node, "right": right}
        return node

    def parse_add(self) -> dict[str, Any]:
        node = self.parse_mul()
        while self.peek() is not None and self.peek()[1] in ("+", "-"):
            op = self.eat()[1]
            right = self.parse_mul()
            node = {"kind": "binop", "op": op, "left": node, "right": right}
        return node

    def parse_mul(self) -> dict[str, Any]:
        node = self.parse_unary()
        while self.peek() is not None and self.peek()[1] in ("*", "/"):
            op = self.eat()[1]
            right = self.parse_unary()
            node = {"kind": "binop", "op": op, "left": node, "right": right}
        return node

    def parse_unary(self) -> dict[str, Any]:
        if self.peek() is not None and self.peek()[1] in ("+", "-"):
            op = self.eat()[1]
            return {"kind": "unary", "op": op, "arg": self.parse_unary()}
        return self.parse_primary()

    def parse_primary(self) -> dict[str, Any]:
        tok = self.peek()
        if tok is None:
            return {"kind": "num", "val": "0"}
        if tok[1] == "(":
            self.eat("(")
            inner = self.parse_cmp()
            if self.peek() is not None and self.peek()[1] == ")":
                self.eat(")")
            return inner
        if tok[0] == "NUMBER":
            self.eat()
            return {"kind": "num", "val": tok[1]}
        if tok[0] == "IDENT":
            ident = self.eat()[1]
            if self.peek() is not None and self.peek()[1] == "(":
                self.eat("(")
                args: list[dict[str, Any]] = []
                kwargs: dict[str, str] = {}
                while self.peek() is not None and self.peek()[1] != ")":
                    if (
                        self.peek()[0] == "IDENT"
                        and self.peek(1) is not None
                        and self.peek(1)[1] == "="
                    ):
                        k = self.eat()[1]
                        self.eat("=")
                        v_node = self.parse_cmp()
                        kwargs[k] = _ast_to_str(v_node)
                    else:
                        args.append(self.parse_cmp())
                    if self.peek() is not None and self.peek()[1] == ",":
                        self.eat(",")
                    else:
                        break
                if self.peek() is not None and self.peek()[1] == ")":
                    self.eat(")")
                return {"kind": "call", "fn": ident, "args": args, "kwargs": kwargs}
            return {"kind": "ident", "name": ident}
        self.eat()
        return {"kind": "ident", "name": tok[1]}


def _ast_to_str(node: dict[str, Any]) -> str:
    k = node["kind"]
    if k == "num":
        return node["val"]
    if k == "ident":
        return node["name"]
    if k == "unary":
        return f"{node['op']}{_ast_to_str(node['arg'])}"
    if k == "binop":
        return f"{_ast_to_str(node['left'])} {node['op']} {_ast_to_str(node['right'])}"
    if k == "call":
        parts = [_ast_to_str(a) for a in node["args"]]
        parts.extend(f"{kk}={vv}" for kk, vv in node["kwargs"].items())
        return f"{node['fn']}({', '.join(parts)})"
    return ""


def _describe_call_step(fn: str, args: list[dict[str, Any]], kwargs: dict[str, str]) -> str:
    arg_strs = [_ast_to_str(a) for a in args]
    if fn == "ts_backfill":
        win = arg_strs[1] if len(arg_strs) > 1 else "?"
        return f"如果今天缺数据，就往前借用最近 {win} 天内最后一次的有效值，防止每天断档闪进闪出。"
    if fn == "ts_rank":
        win = arg_strs[1] if len(arg_strs) > 1 else "?"
        return f"把今天数值放到自己过去 {win} 天历史里排位置（0 到 1），只跟自己比看最近有没有变好或变差。"
    if fn == "ts_zscore":
        win = arg_strs[1] if len(arg_strs) > 1 else "?"
        return f"算当前值比自己过去 {win} 天平均水平偏离了几个标准差（保留突变幅度）。"
    if fn == "ts_std_dev":
        win = arg_strs[1] if len(arg_strs) > 1 else "?"
        return f"算过去 {win} 天平时的晃荡幅度（标准差），常拿来当分母给高波动股降温。"
    if fn == "ts_mean":
        win = arg_strs[1] if len(arg_strs) > 1 else "?"
        return f"算过去 {win} 天的平均值，滤掉单日杂音、让信号更平稳。"
    if fn == "ts_delta":
        win = arg_strs[1] if len(arg_strs) > 1 else "?"
        return f"拿今天的值减去 {win} 天前的值，算绝对变化量。"
    if fn == "ts_decay_linear":
        win = arg_strs[1] if len(arg_strs) > 1 else "?"
        return f"拿过去 {win} 天做加权平均（越近权重越大），顺便压低每天瞎折腾的换手。"
    if fn == "ts_sum":
        win = arg_strs[1] if len(arg_strs) > 1 else "?"
        return f"把过去 {win} 天的值累加起来，看一段时间的累计总量。"
    if fn == "winsorize":
        sd = kwargs.get("std", arg_strs[1] if len(arg_strs) > 1 else "4")
        return f"去极值：把超出 {sd} 倍标准差的奇葩数值拉回门槛线，防单股暴雷又保留普通差距。"
    if fn == "zscore":
        return "横向标准化（减平均再除以标准差），保留每只股票强弱差距。"
    if fn == "rank":
        return "全市场所有股票按大小排队打分（0 到 1），极稳健但不留极值幅度。"
    if fn == "group_rank":
        grp = arg_strs[1] if len(arg_strs) > 1 else "group"
        grp_zh = GROUP_TOKENS.get(grp.lower(), grp)
        return f"只在同组 {grp}（{grp_zh}）内排队比强弱，不赌整个行业同涨同跌。"
    if fn == "group_zscore":
        grp = arg_strs[1] if len(arg_strs) > 1 else "group"
        return f"在同组 {grp} 内做标准化，保留同行内部领先幅度。"
    if fn == "add":
        flt = kwargs.get("filter", "false")
        if flt.lower() == "true":
            return "缺数兼容加法（filter=true 把缺数据的项当作 0），多只股票照算不丢覆盖率。"
        return "把多路信号加在一起合并打分。"
    if fn == "trade_when":
        return "只在触发条件满足时动手调仓（否则沿用老仓或空仓），用来控制换手或抓事件。"
    if fn == "hump":
        hp = kwargs.get("hump", arg_strs[1] if len(arg_strs) > 1 else "?")
        return f"调仓死区刹车 hump={hp}：权重变动低于这个门槛就不交易，压低换手。"
    if fn == "vec_avg":
        return "把同一天的多条明细记录求平均，压成 1 个干净数字（不受条数多寡污染）。"
    if fn == "vec_sum":
        return "把同一天的多条明细记录相加汇总（注意用在新闻上容易混入条数/市值大小）。"
    doc = OPERATOR_DOCS.get(fn)
    return doc["desc"] if doc else f"调用函数 {fn}() 对数据做变换。"


def analyze_expression(
    expr: str,
    field_map: dict[str, dict[str, Any]],
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract referenced fields, operators, datasets, and Step 1->N pipeline cards."""
    tokens = tokenize_fastexpr(expr)
    local_vars: set[str] = set()
    # Identify assigned variable names
    non_space = [(k, v) for k, v in tokens if k != "SPACE"]
    for i in range(len(non_space) - 1):
        if non_space[i][0] == "IDENT" and non_space[i + 1][1] == "=":
            # Make sure it's not a kwarg inside parens by checking prev token
            if i == 0 or non_space[i - 1][1] == ";":
                local_vars.add(non_space[i][1])

    fields_used: list[str] = []
    ops_used: list[str] = []
    groups_used: list[str] = []
    seen_f: set[str] = set()
    seen_o: set[str] = set()
    seen_g: set[str] = set()

    for idx, (kind, val) in enumerate(non_space):
        if kind != "IDENT":
            continue
        is_call = idx + 1 < len(non_space) and non_space[idx + 1][1] == "("
        is_kwarg = idx + 1 < len(non_space) and non_space[idx + 1][1] == "="
        low = val.lower()
        if is_call:
            if low not in seen_o:
                seen_o.add(low)
                ops_used.append(low)
        elif is_kwarg or low in KEYWORDS or val in local_vars:
            continue
        elif low in GROUP_TOKENS:
            if low not in seen_g:
                seen_g.add(low)
                groups_used.append(low)
        elif val in field_map:
            if val not in seen_f:
                seen_f.add(val)
                fields_used.append(val)

    datasets = sorted(
        {field_map[f]["ds"] for f in fields_used if f in field_map and field_map[f]["ds"]}
    )
    categories = sorted(
        {field_map[f]["cat"] for f in fields_used if f in field_map and field_map[f]["cat"]}
    )

    # Build step-by-step pipeline via AST
    steps: list[dict[str, str]] = []
    if fields_used:
        ds_label = " / ".join(datasets) if datasets else "unknown"
        steps.append(
            {
                "stage": "数据输入",
                "title": f"读取 {ds_label} 原始字段（共 {len(fields_used)} 个）",
                "code": ", ".join(fields_used),
                "detail": "；".join(
                    f"{f}（覆盖 {int(round(field_map[f]['cov']*100))}%）"
                    for f in fields_used[:4]
                )
                + (" 等" if len(fields_used) > 4 else ""),
            }
        )

    try:
        stmts = _ExprParser(tokens).parse_program()

        def walk_calls(node: dict[str, Any], out: list[dict[str, Any]]) -> None:
            k = node["kind"]
            if k == "call":
                for a in node["args"]:
                    walk_calls(a, out)
                out.append(node)
            elif k == "binop":
                walk_calls(node["left"], out)
                walk_calls(node["right"], out)
                out.append(node)
            elif k == "unary":
                walk_calls(node["arg"], out)
                if node["op"] == "-":
                    out.append(node)

        seen_codes: set[str] = set()
        for st in stmts:
            if st["kind"] == "assign":
                var_name = st["var"]
                code_str = f"{var_name} = {_ast_to_str(st['expr'])}"
                calls: list[dict[str, Any]] = []
                walk_calls(st["expr"], calls)
                fn_names = [c["fn"] for c in calls if c["kind"] == "call"]
                fn_summary = " → ".join(dict.fromkeys(fn_names)) if fn_names else "表达式计算"
                steps.append(
                    {
                        "stage": f"子通道 {var_name}",
                        "title": f"构造中间信号 {var_name}（{fn_summary}）",
                        "code": code_str,
                        "detail": _describe_call_step(fn_names[-1], calls[-1]["args"], calls[-1]["kwargs"])
                        if calls and calls[-1]["kind"] == "call"
                        else "计算中间比率或差值信号。",
                    }
                )
            else:
                nodes: list[dict[str, Any]] = []
                walk_calls(st["expr"], nodes)
                for n in nodes:
                    cstr = _ast_to_str(n)
                    if cstr in seen_codes:
                        continue
                    seen_codes.add(cstr)
                    if n["kind"] == "call":
                        fn = n["fn"].lower()
                        op_cat = OPERATOR_DOCS.get(fn, {}).get("cat", "变换")
                        steps.append(
                            {
                                "stage": op_cat,
                                "title": f"{fn}()",
                                "code": cstr,
                                "detail": _describe_call_step(fn, n["args"], n["kwargs"]),
                            }
                        )
                    elif n["kind"] == "binop" and n["op"] in ("-", "/", "+", "*"):
                        op_zh = {
                            "-": "两项相减（做差价/偏度/减去偏置）",
                            "/": "两项相除（消除规模或波动率量纲）",
                            "+": "多条线索相加合并",
                            "*": "两项相乘（放大共同共振）",
                        }[n["op"]]
                        steps.append(
                            {
                                "stage": "信号构造",
                                "title": op_zh,
                                "code": cstr,
                                "detail": f"用 `{n['op']}` 把左右两项合在一起，得到无量纲比率或差值信号。",
                            }
                        )
                    elif n["kind"] == "unary" and n["op"] == "-":
                        # Only surface meaningful negation on expressions, not bare negative numbers
                        if n["arg"]["kind"] != "num":
                            steps.append(
                                {
                                    "stage": "方向翻转",
                                    "title": "前面加负号（买低卖高）",
                                    "code": cstr,
                                    "detail": "把分数正负号颠倒过来（原来越高分越买，现在变成越低的值越买，常见于短反转或低风险）。",
                                }
                            )
    except Exception:
        pass

    if settings:
        neut = settings.get("neutralization", "NONE")
        decay = settings.get("decay", 0)
        trunc = settings.get("truncation", 0.08)
        univ = settings.get("universe", "TOP3000")
        nan_h = settings.get("nanHandling", "OFF")
        steps.append(
            {
                "stage": "组合落地",
                "title": f"{univ} · {neut} 中性化 · decay={decay}",
                "code": f"universe={univ}, neutralization={neut}, decay={decay}, truncation={trunc}, nanHandling={nan_h}",
                "detail": (
                    f"在 {univ} 股票池内按 {neut} 做行业/板块中性化（只比组内强弱不赌大方向），"
                    f"用 {decay} 天时间衰减平滑掉每日杂音，单只股票最大仓位截断在 {trunc}，缺数处理={nan_h}。"
                ),
            }
        )

    return {
        "fields": fields_used,
        "operators": ops_used,
        "groups": groups_used,
        "datasets": datasets,
        "categories": categories,
        "steps": steps[:8],
    }


# ---------------------------------------------------------------------------
# Plain-Chinese Core Formula ("去杂项伪代码") & Bottleneck ("卡在哪") Engine
# ---------------------------------------------------------------------------
FIELD_SHORT_ZH: dict[str, str] = {
    # fundamental6
    "enterprise_value": "企业价值(EV)",
    "fnd6_cptmfmq_saleq": "单季营收",
    "fnd6_cptnewqv1300_oibdpq": "单季EBITDA",
    "fnd6_cptmfmq_ceqq": "单季净资产",
    "fnd6_cptmfmq_atq": "单季总资产",
    "fnd6_newqv1300_xoprq": "单季营业费用",
    "fnd6_cptnewqv1300_rectq": "单季应收账款",
    "fnd6_drc": "递延收入",
    "operating_income": "单季营业利润",
    "invested_capital": "投入资本",
    "assets": "总资产",
    "equity": "股东净资产",
    "income": "净利润",
    "cashflow_op": "经营现金流",
    "cashflow_fin": "筹资现金流",
    "capex": "资本开支",
    "cash": "现金",
    "debt": "总债务",
    "cogs": "营业成本",
    "ebit": "息税前利润(EBIT)",
    "ebitda": "折旧前利润(EBITDA)",
    "sales": "营业收入",
    "sales_ps": "单季每股营收",
    "sales_growth": "单季营收增速",
    "bookvalue_ps": "每股净资产",
    "current_ratio": "流动比率",
    "goodwill": "商誉",
    "interest_expense": "利息费用",
    "inventory": "存货",
    "receivable": "应收账款",
    "retained_earnings": "留存收益",
    # fundamental2
    "fn_comp_options_grants_a": "年报期权授予数",
    "fn_comp_non_opt_grants_a": "年报限制性股票授予数",
    "fn_comp_non_opt_nonvested_number_a": "未归属限制性股票数",
    "fn_comp_not_rec_a": "未确认股权补偿",
    "fn_allocated_share_based_compensation_expense_q": "单季股权激励费用",
    "fn_entity_common_stock_shares_out_a": "总股本",
    "fn_entity_common_stock_shares_out_q": "单季总股本",
    "fn_def_tax_assets_liab_net_a": "递延税净额",
    "fn_income_tax_expense_a": "所得税费用",
    "fn_accum_oth_income_loss_net_of_tax_q": "其他综合收益(AOCI)",
    "fn_new_shares_options_a": "行权新增股数",
    "fn_op_lease_min_pay_due_a": "经营租赁最低应付额",
    "fn_op_lease_rent_exp_a": "经营租赁租金费用",
    # analyst4
    "anl4_adjusted_netincome_ft": "调整后净利润预测口径",
    "anl4_bvps_flag": "每股净资产预测口径",
    "anl4_capex_flag": "资本开支预测口径",
    "anl4_cff_flag": "筹资现金流预测口径",
    "anl4_ebitda_flag": "EBITDA预测口径",
    "anl4_epsa_flag": "调整后EPS预测口径",
    "anl4_epsr_flag": "GAAP每股盈利口径",
    "anl4_fcf_flag": "自由现金流预测口径",
    "anl4_flag_erbfintax": "息税前利润预测口径",
    "actual_eps_value_quarterly": "季度实际每股盈利",
    "actual_sales_value_quarterly": "季度实际营收",
    "anl4_qfv4_median_eps": "季度EPS一致预期中位数",
    "anl4_qfv4_dts_spe": "季度EPS预期分歧度",
    "anl4_qf_az_eps_mean": "季度EPS预期均值",
    "anl4_qf_az_eps_number": "季度EPS覆盖人数",
    "anl4_afv4_eps_high": "年度EPS最高预期",
    "anl4_afv4_eps_low": "年度EPS最低预期",
    "anl4_afv4_eps_mean": "年度EPS预期均值",
    "anl4_afv4_median_eps": "年度EPS预期中位数",
    "anl4_adxqfv110_pu": "季度预期上调家数",
    "anl4_adxqfv110_down": "季度预期下调家数",
    "anl4_adxqfv110_numest": "季度预测总数",
    "anl4_basicconafv110_pu": "年度预期上调家数",
    "anl4_basicconafv110_down": "年度预期下调家数",
    "anl4_basicconafv110_numest": "年度预测总数",
    "anl4_basicdetailrec_ratingvalue": "分析师评级得分",
    "anl4_eaz2lrec_ratingvalue": "分析师评级均值",
    "anl4_cfo_low": "经营现金流最低预期",
    "anl4_fs_detail_estimates_advanced_af_nd_cfo_median": "经营现金流预期中位数",
    "anl4_fs_detail_estimates_advanced_af_nd_ebit_mean": "年度EBIT预期均值",
    "est_netprofit_adj": "调整后净利润预期均值",
    "est_shequity": "股东权益预期均值",
    "highest_sales_estimate": "年度营收最高预期",
    "lowest_sales_estimate": "年度营收最低预期",
    "sales_estimate_average_annual": "年度营收预期均值",
    "sales_estimate_average_quarterly": "季度营收预期均值",
    "max_adjusted_net_income_guidance": "调整后净利指引上限",
    # model16
    "fscore_bfl_value": "成品价值评分",
    "fscore_bfl_quality": "成品盈利质量评分",
    "fscore_bfl_profitability": "成品盈利能力评分",
    "fscore_bfl_growth": "成品成长评分",
    "fscore_bfl_momentum": "成品动量评分",
    "fscore_bfl_total": "成品多因子总分",
    "fscore_bfl_surface_accel": "评分加速度",
    "fscore_value": "价值综合分",
    "fscore_quality": "盈利质量综合分",
    "fscore_momentum": "动量综合分",
    "cashflow_efficiency_rank_derivative": "现金流效率变化值",
    "analyst_revision_rank_derivative": "分析师修正变化值",
    "composite_factor_score_derivative": "综合因子变化值",
    "earnings_certainty_rank_derivative": "盈利确定性变化值",
    "growth_potential_rank_derivative": "成长潜力变化值",
    "relative_valuation_rank_derivative": "相对估值变化值",
    "multi_factor_acceleration_score_derivative": "多因子加速变化值",
    "multi_factor_static_score_derivative": "多因子静态变化值",
    # news12 / news18 / socialmedia12
    "news_eps_actual": "新闻披露每股盈利",
    "news_eod_close": "新闻库当日收盘价",
    "news_curr_vol": "新闻日成交量",
    "news_main_vwap": "主时段均价",
    "news_post_vwap": "盘后均价",
    "news_tot_ticks": "当日成交笔数",
    "news_high_exc_stddev": "盘中高点偏离度",
    "news_low_exc_stddev": "盘中低点偏离度",
    "nws12_afterhsz_sl": "盘后多空优势标记",
    "nws18_qcm": "高置信相关新闻情绪",
    "nws18_nip": "新闻短期冲击分",
    "nws18_ghc_lna": "分析师评级变动新闻",
    "rp_ess_earnings": "财报事件新闻情绪",
    "rp_ess_ratings": "评级事件新闻情绪",
    "rp_css_business": "商业综合新闻情绪",
    "mean_composite_sentiment_score": "全量新闻平均情绪",
    "scl12_buzz": "社媒讨论热度",
    "snt_social_value": "Twitter情绪Z值",
    "snt_social_volume": "Twitter讨论热度",
    "snt_social_value_fast_d1": "Twitter情绪Z值(fast_d1)",
    "snt_social_volume_fast_d1": "Twitter讨论热度(fast_d1)",
    # pv1 / pv13
    "returns": "日涨跌幅",
    "close": "收盘价",
    "volume": "成交量",
    "vwap": "成交均价",
    "rel_ret_all": "同行关联股日涨跌幅",
}

FIELD_PATTERNS_ZH: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^implied_volatility_call_(\d+)$"), r"\1天看涨隐波"),
    (re.compile(r"^implied_volatility_put_(\d+)$"), r"\1天看跌隐波"),
    (re.compile(r"^implied_volatility_mean_skew_(\d+)$"), r"\1天隐波偏斜度"),
    (re.compile(r"^implied_volatility_mean_(\d+)$"), r"\1天平均隐波"),
    (re.compile(r"^historical_volatility_(\d+)$"), r"\1天历史波动率"),
    (re.compile(r"^parkinson_volatility_(\d+)$"), r"\1天振幅波动率"),
    (re.compile(r"^forward_price_(\d+)$"), r"\1天远期价"),
    (re.compile(r"^pcr_oi_(\d+)$"), r"\1天看跌/看涨持仓比"),
    (re.compile(r"^pcr_vol_(\d+)$"), r"\1天看跌/看涨成交比"),
    (re.compile(r"^call_breakeven_(\d+)$"), r"\1天看涨打平价"),
    (re.compile(r"^put_breakeven_(\d+)$"), r"\1天看跌打平价"),
    (re.compile(r"^option_breakeven_(\d+)$"), r"\1天期权打平价"),
    (re.compile(r"^beta_last_(\d+)_days_spy$"), r"\1天大盘弹性(Beta)"),
    (re.compile(r"^unsystematic_risk_last_(\d+)_days$"), r"\1天独立风险占比"),
    (re.compile(r"^systematic_risk_last_(\d+)_days$"), r"\1天大盘同步占比"),
    (re.compile(r"^correlation_last_(\d+)_days_spy$"), r"\1天与大盘相关性"),
]

PLUMBING_UNWRAP_OPS = {
    "ts_backfill",
    "group_backfill",
    "rank",
    "group_rank",
    "zscore",
    "group_zscore",
    "group_neutralize",
    "winsorize",
    "normalize",
    "scale",
    "ts_rank",
    "ts_zscore",
    "ts_mean",
    "ts_decay_linear",
    "ts_sum",
    "hump",
    "signed_power",
    "vec_avg",
    "vec_sum",
    "vec_stddev",
    "quantile",
    "pasteurize",
    "clamp",
    "tail",
    "truncate",
}


def field_short_zh(fid: str) -> str:
    if fid in FIELD_SHORT_ZH:
        return FIELD_SHORT_ZH[fid]
    for pat, repl in FIELD_PATTERNS_ZH:
        if pat.match(fid):
            return pat.sub(repl, fid)
    return fid


def _is_tiny_const(node: dict[str, Any]) -> bool:
    if node["kind"] != "num":
        return False
    try:
        v = abs(float(node["val"]))
        return 0 < v <= 0.05
    except ValueError:
        return False


def _is_half_const(node: dict[str, Any]) -> bool:
    return node["kind"] == "num" and node["val"] in ("0.5", ".5")


def _strip_core_ast(node: dict[str, Any], env: dict[str, dict[str, Any]]) -> dict[str, Any]:
    k = node["kind"]
    if k == "ident":
        name = node["name"]
        if name in env:
            return env[name]
        return {"kind": "atom", "text": field_short_zh(name)}
    if k == "num":
        return {"kind": "num", "val": node["val"]}
    if k == "unary":
        inner = _strip_core_ast(node["arg"], env)
        if node["op"] == "+":
            return inner
        if inner["kind"] == "unary" and inner["op"] == "-":
            return inner["arg"]
        return {"kind": "unary", "op": "-", "arg": inner}
    if k == "binop":
        op = node["op"]
        left = _strip_core_ast(node["left"], env)
        right = _strip_core_ast(node["right"], env)
        # Drop epsilon guards (+ 0.001 / + 0.01) and rank zero-centering (- 0.5)
        if op == "+" and _is_tiny_const(right):
            return left
        if op == "+" and _is_tiny_const(left):
            return right
        if op == "-" and _is_half_const(right):
            return left
        return {"kind": "binop", "op": op, "left": left, "right": right}
    if k == "call":
        fn = node["fn"].lower()
        args = node["args"]
        if fn in PLUMBING_UNWRAP_OPS and args:
            return _strip_core_ast(args[0], env)
        if fn == "log" and args:
            return _strip_core_ast(args[0], env)
        if fn == "add" and len(args) >= 2:
            cur = _strip_core_ast(args[0], env)
            for a in args[1:]:
                cur = {"kind": "binop", "op": "+", "left": cur, "right": _strip_core_ast(a, env)}
            return cur
        if fn == "subtract" and len(args) >= 2:
            return {
                "kind": "binop",
                "op": "-",
                "left": _strip_core_ast(args[0], env),
                "right": _strip_core_ast(args[1], env),
            }
        if fn == "divide" and len(args) >= 2:
            return {
                "kind": "binop",
                "op": "/",
                "left": _strip_core_ast(args[0], env),
                "right": _strip_core_ast(args[1], env),
            }
        if fn == "multiply" and len(args) >= 2:
            cur = _strip_core_ast(args[0], env)
            for a in args[1:]:
                cur = {"kind": "binop", "op": "*", "left": cur, "right": _strip_core_ast(a, env)}
            return cur
        if fn == "trade_when" and len(args) >= 2:
            return _strip_core_ast(args[1], env)
        if fn == "if_else" and len(args) >= 2:
            return _strip_core_ast(args[1], env)
        if fn == "ts_delta" and args:
            inner = _strip_core_ast(args[0], env)
            return {"kind": "atom", "text": f"{_render_core_ast(inner)}的变化"}
        if fn == "ts_std_dev" and args:
            inner = _strip_core_ast(args[0], env)
            return {"kind": "atom", "text": f"{_render_core_ast(inner)}的波动率"}
        if fn == "abs" and args:
            inner = _strip_core_ast(args[0], env)
            return {"kind": "atom", "text": f"|{_render_core_ast(inner)}|"}
        if fn == "sqrt" and args:
            inner = _strip_core_ast(args[0], env)
            return {"kind": "atom", "text": f"√({_render_core_ast(inner)})"}
        if fn == "ts_corr" and len(args) >= 2:
            a_txt = _render_core_ast(_strip_core_ast(args[0], env))
            b_txt = _render_core_ast(_strip_core_ast(args[1], env))
            return {"kind": "atom", "text": f"相关性({a_txt}, {b_txt})"}
        if args:
            return _strip_core_ast(args[0], env)
    return {"kind": "atom", "text": ""}


def _flatten_add(node: dict[str, Any]) -> list[dict[str, Any]]:
    if node["kind"] == "binop" and node["op"] == "+":
        return _flatten_add(node["left"]) + _flatten_add(node["right"])
    return [node]


def _render_core_ast(node: dict[str, Any], parent_prec: int = 0) -> str:
    k = node["kind"]
    if k == "atom":
        return node["text"]
    if k == "num":
        return node["val"]
    if k == "unary":
        inner = node["arg"]
        # Simplify -(a - b) -> 反向：(a − b) only at top level; inside use -(...)
        if parent_prec == 0:
            inner_txt = _render_core_ast(inner, 2)
            return f"反向：{inner_txt}"
        inner_txt = _render_core_ast(inner, 3)
        return f"−{inner_txt}"
    if k == "binop":
        op = node["op"]
        if op == "+":
            terms = _flatten_add(node)
            rendered = [_render_core_ast(t, 1) for t in terms]
            # Deduplicate trivial identical spaces
            sep = "  +  " if len(rendered) <= 3 else "\n+ "
            res = sep.join(rendered)
            return f"({res})" if parent_prec > 1 else res
        prec = 1 if op == "-" else 2
        sym = {"-": " − ", "*": " × ", "/": " ÷ "}.get(op, f" {op} ")
        l_txt = _render_core_ast(node["left"], prec)
        r_prec = prec + 1 if op in ("-", "/") else prec
        r_txt = _render_core_ast(node["right"], r_prec)
        res = f"{l_txt}{sym}{r_txt}"
        return f"({res})" if parent_prec > prec else res
    return ""


def build_core_formula_zh(expr: str) -> str:
    """Convert raw FastExpr into clean Chinese core pseudocode without window/wrapper noise."""
    if not expr or not expr.strip():
        return "—"
    try:
        tokens = tokenize_fastexpr(expr)
        stmts = _ExprParser(tokens).parse_program()
        env: dict[str, dict[str, Any]] = {}
        last_node: dict[str, Any] | None = None
        for st in stmts:
            if st["kind"] == "assign":
                env[st["var"]] = _strip_core_ast(st["expr"], env)
            else:
                last_node = _strip_core_ast(st["expr"], env)
        if last_node is None and stmts:
            last_node = env.get(stmts[-1].get("var", ""))
        if last_node is None:
            return expr
        out = _render_core_ast(last_node, 0).strip()
        return out or expr
    except Exception:
        return expr


def build_stuck_auto(
    a: dict[str, Any],
    is_passing: bool,
    err_tags: list[str],
    max_corr: float | None,
    corr_state: str,
) -> dict[str, str]:
    """Produce a concise plain-Chinese '卡在哪儿了 / 结论' verdict + tone (pass/warn/fail)."""
    status = str(a.get("status") or "UNSUBMITTED")
    sh = a.get("sharpe")
    fit = a.get("fitness")
    to = a.get("turnover")
    dd = a.get("drawdown")
    te = a.get("test_sharpe")

    if status == "ACTIVE":
        return {"tone": "pass", "text": f"已上线主力（Sharpe {sh:.2f} / Fitness {fit:.2f}）" if isinstance(sh, (int, float)) and isinstance(fit, (int, float)) else "已上线主力"}

    if is_passing:
        if corr_state == "unknown":
            return {"tone": "warn", "text": "过线了，但缺净值数据，算不出和已上线因子的相关"}
        if corr_state == "locked":
            return {"tone": "fail", "text": f"卡在这：和已有因子太像（相关 {max_corr:.2f}），Sharpe 也没高出 10%，交不了"}
        if corr_state == "exempt":
            return {"tone": "warn", "text": f"和已有因子很像（相关 {max_corr:.2f}），但 Sharpe 高出 10%，可以走例外提交"}
        if isinstance(te, (int, float)) and te < 0.30:
            return {"tone": "warn", "text": f"卡在这：近一年测试期太弱（Test {te:.2f}），像吃老本"}
        if isinstance(sh, (int, float)) and sh >= 1.60 and isinstance(fit, (int, float)) and fit >= 1.50:
            return {"tone": "pass", "text": "全部指标达到精品线，可纳入候选挑一条提交"}
        return {"tone": "warn", "text": f"过了基础门槛，但还不够精品（Sharpe {sh:.2f} / Fitness {fit:.2f}）" if isinstance(sh, (int, float)) and isinstance(fit, (int, float)) else "过了基础门槛，还不够精品"}

    reasons: list[str] = []
    if "SUB_UNIV_FAIL" in err_tags:
        reasons.append("大盘股子池没过线（全靠小票撑着）")
    if isinstance(dd, (int, float)) and dd > 0.25:
        reasons.append(f"最大回撤飙到 {dd*100:.1f}%，遇上换风格亏太狠")
    if "LOW_TURNOVER" in err_tags and isinstance(to, (int, float)):
        reasons.append(f"换手率被冻死了（仅 {to*100:.2f}%）")
    elif "HIGH_TURNOVER" in err_tags and isinstance(to, (int, float)):
        reasons.append(f"换手太高（{to*100:.1f}%），天天倒腾仓位")
    if isinstance(sh, (int, float)):
        if sh < -0.5:
            reasons.append(f"Sharpe 是负的（{sh:.2f}），方向反了，加负号可以翻正试试")
        elif abs(sh) < 0.6:
            reasons.append(f"Sharpe 只有 {sh:.2f}，看不出什么规律")
        elif sh < 1.25:
            reasons.append(f"有点苗头但还不够强（Sharpe {sh:.2f}，离 1.25 还差一截）")
        elif isinstance(fit, (int, float)) and fit < 1.0:
            reasons.append(f"Sharpe 够了，但性价比不够（Fitness {fit:.2f} < 1.0）")
    if max_corr is not None and abs(max_corr) >= 0.70:
        reasons.append(f"和老因子太像（相关 {max_corr:.2f}）")
    if not reasons:
        reasons.append("有检查项没通过，需继续调整")

    tone = "warn" if (isinstance(sh, (int, float)) and abs(sh) >= 0.8 and not (isinstance(dd, (int, float)) and dd > 0.25)) else "fail"
    return {"tone": tone, "text": "卡在这：" + "；".join(reasons[:2])}


# ---------------------------------------------------------------------------
# SKILL.md Parser (Templates, Diagnosis Table, Core Rules, Empirical Log)
# ---------------------------------------------------------------------------
def parse_skill_md(path: Path, journal_path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"templates": [], "diagnostics": [], "rules": [], "history": []}
    text = path.read_text(encoding="utf-8")

    # 1. Templates in Section 4.1
    templates: list[dict[str, str]] = []
    m_tpl = re.search(r"### 4\.1.*?```fastexpr\s*(.*?)```", text, re.S)
    if m_tpl:
        block = m_tpl.group(1).strip()
        cur_title = ""
        cur_lines: list[str] = []
        for line in block.splitlines():
            s = line.strip()
            if s.startswith("--"):
                if cur_title and cur_lines:
                    templates.append({"title": cur_title, "code": "\n".join(cur_lines)})
                cur_title = s.lstrip("- ").strip()
                cur_lines = []
            elif s:
                cur_lines.append(s)
        if cur_title and cur_lines:
            templates.append({"title": cur_title, "code": "\n".join(cur_lines)})

    # 2. Diagnosis table in Section 6
    diagnostics: list[dict[str, str]] = []
    m_diag = re.search(r"## 6\..*?\n(.*?)\n---", text, re.S)
    if m_diag:
        for line in m_diag.group(1).splitlines():
            s = line.strip()
            if not s.startswith("|") or "---" in s or "症状" in s:
                continue
            cols = [c.strip() for c in s.strip("|").split("|")]
            if len(cols) >= 3:
                diagnostics.append({"symptom": cols[0], "cause": cols[1], "fix": cols[2]})

    # 3. Core rules in Section 10
    rules: list[str] = []
    m_rules = re.search(r"## 10\..*?\n(.*?)\n---", text, re.S)
    if m_rules:
        for line in m_rules.group(1).splitlines():
            m = re.match(r"^\s*\d+\.\s+(.*)$", line)
            if m:
                rules.append(m.group(1).strip())

    # 4. Dated entries from the private research journal
    history: list[dict[str, Any]] = []
    if journal_path.is_file():
        chunks = re.split(r"\n(?=###\s+)", journal_path.read_text(encoding="utf-8"))
        for ch in chunks:
            ch = ch.strip()
            if not ch.startswith("### "):
                continue
            lines = ch.splitlines()
            title = lines[0].lstrip("# ").strip()
            if not re.match(r"^20\d\d-\d\d-\d\d", title):
                continue
            bjt_date = title[:10]
            m_utc = re.match(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})\s+UTC", title)
            if m_utc:
                try:
                    dt_utc = datetime.fromisoformat(f"{m_utc.group(1)}T{m_utc.group(2)}:00+00:00")
                    bjt_date = dt_utc.astimezone(BJT_TZ).date().isoformat()
                except ValueError:
                    pass
            bullets = [
                ln.strip().lstrip("- ").strip()
                for ln in lines[1:]
                if ln.strip() and not ln.strip().startswith("---")
            ]
            full_txt = title + " " + " ".join(bullets)
            ds_mentioned = [ds for ds in DATASET_META_ZH if ds in full_txt]
            history.append({
                "title": title,
                "bjt_date": bjt_date,
                "datasets": ds_mentioned,
                "bullets": bullets,
            })

    return {
        "templates": templates,
        "diagnostics": diagnostics,
        "rules": rules,
        "history": history,
    }


# ---------------------------------------------------------------------------
# Correlation, PnL Downsampling & Auto Error Classification
# ---------------------------------------------------------------------------
def downsample_pnl(pnl: list[float], max_points: int = 160) -> list[float]:
    if not pnl:
        return []
    n = len(pnl)
    if n <= max_points:
        return [round(float(x), 0) for x in pnl]
    idxs = [round(i * (n - 1) / (max_points - 1)) for i in range(max_points)]
    return [round(float(pnl[i]), 0) for i in idxs]


def classify_error_tags(
    alpha: dict[str, Any],
    max_corr: float | None,
    quick_sim_rec: dict[str, Any] | None,
) -> tuple[list[str], list[str]]:
    """Return (error_tags, auto_diagnoses) for the Error Notebook."""
    tags: list[str] = []
    diags: list[str] = []

    sh = alpha.get("sharpe")
    fit = alpha.get("fitness")
    to = alpha.get("turnover")
    dd = alpha.get("drawdown")
    tr = alpha.get("train_sharpe")
    te = alpha.get("test_sharpe")
    expr = alpha.get("expression") or ""
    status = alpha.get("status")

    recorded = core.failed_checks(alpha)
    if recorded is None:
        recorded = (quick_sim_rec or {}).get("failed_checks") or []
    if recorded:
        for fc in recorded:
            if fc == "LOW_SUB_UNIVERSE_SHARPE":
                tags.append("SUB_UNIV_FAIL")
                diags.append("大盘子池（Sub-Universe）没过线，说明分数主要靠小盘股噪声撑起来；建议对差异做比率归一化，或直接切大盘宇宙 TOP1000。")
            elif fc == "CONCENTRATED_WEIGHT":
                tags.append("WEIGHT_CONC")
                diags.append("单股权重太集中（仓位全压在极少数票上），建议加 ts_backfill 补齐缺数，再配合 rank 或 winsorize 去极值。")

    if sh is not None and sh < 1.25:
        if sh < 0:
            tags.append("NEG_SHARPE")
            diags.append(f"Sharpe 是负数（{sh:.2f}），先想清楚是不是买卖方向写反了（前面加负号就能翻正），并瞄一眼大盘子池有没有藏着信号。")
        else:
            tags.append("LOW_SHARPE")
            diags.append(f"Sharpe 只有 {sh:.2f}（低于 1.25 门槛），说明底层信号偏弱，要换更有预测力的字段、改窗口或切更适合的股票池。")

    if fit is not None and fit < 1.0:
        tags.append("LOW_FITNESS")
        if to is not None and to > 0.35:
            diags.append(f"Fitness 只有 {fit:.2f} 没达标，主要是每天换手太高（TO {to*100:.1f}%）把每笔收益摊薄了；短反转别硬压换手，想拿低换手要换慢数据。")
        else:
            diags.append(f"Fitness 只有 {fit:.2f}（低于 1.0），需要用去极值保幅或尾部幂放大拉高收益率，或提高 Sharpe。")

    if to is not None and to < 0.01:
        tags.append("LOW_TURNOVER")
        diags.append(f"换手率过低（{to*100:.2f}% < 1%，几乎冻结不动），常见原因是 hump 门槛设太大（TOP3000 下 0.01 太大）或触发条件过严。")
    elif to is not None and to > 0.45:
        tags.append("HIGH_TURNOVER")
        diags.append(f"换手偏高（{to*100:.1f}%），每笔交易利润（Margin）较薄，适合作为跟慢因子互补的负相关减震器，想降换手得换慢数据源。")

    if dd is not None and dd > 0.25:
        tags.append("HIGH_DRAWDOWN")
        diags.append(f"最大回撤偏大（{dd*100:.1f}%），排查是不是缺数闪烁、极端异常股没截断，或者暗中扛了价值/成长大风格切换风险。")

    if tr is not None and te is not None:
        if tr >= 0.8 and te <= 0.0:
            tags.append("OOS_DECAY")
            diags.append(f"样本外明显失效（训练期 {tr:.2f} → 测试期 {te:.2f}），多半是针对老行情过拟合，或者吃中某两年的风格风口。")
        elif tr >= 1.5 and te < tr * 0.55:
            tags.append("OOS_DECAY")
            diags.append(f"测试期（{te:.2f}）明显不如训练期（{tr:.2f}），建议立刻查 5 年逐年 Sharpe 看是不是只靠某一年赚钱。")

    if max_corr is not None and abs(max_corr) >= 0.65 and status != "ACTIVE":
        tags.append("HIGH_CORR")
        diags.append(f"跟手里已上线的 ACTIVE 因子 4 年日收益相关高达 {max_corr:+.2f}，在同逻辑下微调参数降不下来，必须换不同报表维度或跨数据集。")

    if "trade_when" in expr and (sh is None or sh < 1.25):
        diags.append("公式里用了 trade_when 锁仓：如果底层是只有 1–3 天寿命的短线信号，锁仓不卖会拿着过期废仓位把收益拖垮。")
    if "hump(" in expr and to is not None and to < 0.02:
        diags.append("在 TOP3000 里单只股票平均才占 0.03%，这里的 hump 参数设太大了，应从 0.0005–0.001 小步试起。")

    # Deduplicate while preserving order
    return list(dict.fromkeys(tags)), list(dict.fromkeys(diags))


def merge_exported_notes(notes_path: Path, export_path: Path) -> None:
    """Merge browser-exported JSON notes into `config/alpha_notes.json` cleanly."""
    if not export_path.is_file():
        raise FileNotFoundError(f"Exported notes file not found: {export_path}")
    base = {"version": 1, "alphas": {}, "fields": {}, "streak_extra_dates": []}
    if notes_path.is_file():
        base = json.loads(notes_path.read_text(encoding="utf-8"))
        base.setdefault("alphas", {})
        base.setdefault("fields", {})
        base.setdefault("streak_extra_dates", [])

    incoming = json.loads(export_path.read_text(encoding="utf-8"))
    for aid, rec in (incoming.get("alphas") or {}).items():
        cur = base["alphas"].get(aid) or {}
        if isinstance(rec, str):
            cur["user_note"] = rec
        elif isinstance(rec, dict):
            cur.update({k: v for k, v in rec.items() if v not in (None, "", [])})
        base["alphas"][aid] = cur

    for fid, note in (incoming.get("fields") or {}).items():
        if note:
            base["fields"][fid] = note

    extra_dates = set(base.get("streak_extra_dates") or [])
    extra_dates.update(incoming.get("streak_extra_dates") or [])
    base["streak_extra_dates"] = sorted(extra_dates)

    notes_path.parent.mkdir(parents=True, exist_ok=True)
    notes_path.write_text(json.dumps(base, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Merged notes from {export_path} into {notes_path}")


# ---------------------------------------------------------------------------
# Assemble Complete Payload
# ---------------------------------------------------------------------------
def build_payload() -> dict[str, Any]:
    # 1. Load 4,367 fields & optional Chinese field descriptions
    raw_fields = json.loads(FIELDS_PATH.read_text(encoding="utf-8"))
    zh_by_id: dict[str, str] = {}
    zh_by_desc: dict[str, str] = {}
    if FIELD_DESC_ZH_PATH.is_file():
        try:
            _zh_doc = json.loads(FIELD_DESC_ZH_PATH.read_text(encoding="utf-8"))
            zh_by_id = _zh_doc.get("by_id") or {}
            zh_by_desc = _zh_doc.get("by_desc") or {}
        except Exception:
            pass
    field_map: dict[str, dict[str, Any]] = {}
    compact_fields: list[list[Any]] = []
    ds_field_counts: Counter[str] = Counter()
    ds_cov_sum: defaultdict[str, float] = defaultdict(float)
    ds_cat_map: dict[str, str] = {}
    ds_name_map: dict[str, str] = {}

    for f in raw_fields:
        fid = str(f["id"])
        ds = str((f.get("dataset") or {}).get("id") or "unknown")
        ds_name = str((f.get("dataset") or {}).get("name") or ds)
        cat = str((f.get("category") or {}).get("id") or "unknown")
        ftype = str(f.get("type") or "")
        cov = round(float(f.get("coverage") or 0.0), 3)
        ac = int(f.get("alphaCount") or 0)
        desc = str(f.get("description") or "").strip()
        desc_short = desc[:180]
        desc_zh = str(zh_by_id.get(fid) or zh_by_desc.get(desc_short) or zh_by_desc.get(desc) or "").strip()

        field_map[fid] = {
            "id": fid,
            "ds": ds,
            "cat": cat,
            "type": ftype,
            "cov": cov,
            "ac": ac,
            "desc": desc,
            "desc_zh": desc_zh,
        }
        compact_fields.append([fid, ds, cat, ftype, cov, ac, desc_short, desc_zh])
        ds_field_counts[ds] += 1
        ds_cov_sum[ds] += cov
        ds_cat_map[ds] = cat
        ds_name_map[ds] = ds_name

    # 2. Load optional local Chinese notes & dataset mining playbooks
    notes_doc = {"alphas": {}, "fields": {}, "streak_extra_dates": []}
    if NOTES_PATH.is_file():
        try:
            notes_doc = json.loads(NOTES_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass

    playbooks_doc = {"framework": None, "datasets": []}
    if PLAYBOOKS_PATH.is_file():
        try:
            playbooks_doc = json.loads(PLAYBOOKS_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass

    glossary_doc = {"glossary": [], "playbook_plain": {"templates": [], "diagnostics": [], "rules": []}}
    if GLOSSARY_PATH.is_file():
        try:
            glossary_doc = json.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass

    # 3. Load queue + quick_sim_state
    queue_doc = {"default_settings": {}, "items": []}
    if QUEUE_PATH.is_file():
        queue_doc = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    state_doc = {"completed": {}, "runs": []}
    if STATE_PATH.is_file():
        state_doc = json.loads(STATE_PATH.read_text(encoding="utf-8"))

    quick_by_alpha_id: dict[str, dict[str, Any]] = {}
    streak_dates: set[str] = set(notes_doc.get("streak_extra_dates") or [])
    for rec in (state_doc.get("completed") or {}).values():
        if rec.get("alpha_id"):
            quick_by_alpha_id[rec["alpha_id"]] = rec
        if rec.get("et_date"):
            streak_dates.add(rec["et_date"])
    for run in state_doc.get("runs") or []:
        if run.get("et_date") and run.get("action") in ("simulated", "skipped"):
            streak_dates.add(run["et_date"])

    # Resolve queue items + analyze expressions
    q_defaults = dict(queue_doc.get("default_settings") or {})
    queue_items: list[dict[str, Any]] = []
    queued_fields: set[str] = set()
    queued_ds_fields: defaultdict[str, set[str]] = defaultdict(set)

    for item in queue_doc.get("items") or []:
        merged_settings = dict(q_defaults)
        merged_settings.update(item.get("settings") or {})
        ana = analyze_expression(item["expression"], field_map, merged_settings)
        comp = (state_doc.get("completed") or {}).get(item["id"])
        is_done = bool(comp and comp.get("status") == "done")
        if not is_done:
            for fid in ana["fields"]:
                queued_fields.add(fid)
                queued_ds_fields[field_map[fid]["ds"]].add(fid)
        queue_items.append(
            {
                "id": item["id"],
                "dataset": item.get("dataset"),
                "hypothesis": item.get("hypothesis", ""),
                "hypothesis_zh": item.get("hypothesis_zh", ""),
                "expression": item["expression"],
                "core_formula_zh": item.get("formula_zh") or build_core_formula_zh(item["expression"]),
                "settings": merged_settings,
                "status": "done" if is_done else "pending",
                "result": comp,
                "analysis": ana,
            }
        )

    # 4. Load alpha_db.json
    db_raw = core.load_db(ALPHA_DB_PATH)
    alphas_dict: dict[str, dict[str, Any]] = db_raw["alphas"]
    returns = core.Returns(db_raw)
    rules = core.load_rules()

    # Merge any completed quick_sim alphas not yet synced into alpha_db.json
    for aid, qrec in quick_by_alpha_id.items():
        if aid not in alphas_dict:
            qitem = next((q for q in queue_items if q["id"] == qrec.get("item_id")), None)
            alphas_dict[aid] = {
                "status": "UNSUBMITTED",
                "grade": qrec.get("grade"),
                "single_dataset": True,
                "expression": qrec.get("expression", ""),
                "settings": qitem["settings"] if qitem else {},
                "sharpe": qrec.get("sharpe"),
                "train_sharpe": qrec.get("train_sharpe"),
                "test_sharpe": qrec.get("test_sharpe"),
                "fitness": qrec.get("fitness"),
                "returns": qrec.get("returns"),
                "turnover": qrec.get("turnover"),
                "drawdown": qrec.get("drawdown"),
                "margin": qrec.get("margin"),
                "pnl": [],
            }

    # Collect ACTIVE alphas with PnLs for correlation
    active_ids = [
        aid for aid, a in alphas_dict.items() if a.get("status") == "ACTIVE"
    ]
    active_ids.sort(key=lambda x: -(alphas_dict[x].get("fitness") or 0))

    # Build enriched alpha list
    alphas_out: list[dict[str, Any]] = []
    field_usage: defaultdict[str, dict[str, Any]] = defaultdict(
        lambda: {"tested": 0, "active": 0, "passing": 0, "best_sharpe": None, "alpha_ids": []}
    )
    ds_alpha_stats: defaultdict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "tested_alphas": 0,
            "active_alphas": 0,
            "passing_alphas": 0,
            "tested_fields": set(),
            "active_fields": set(),
            "best_sharpe": None,
            "best_fitness": None,
            "best_alpha_id": None,
        }
    )

    for aid, a in alphas_dict.items():
        expr = str(a.get("expression") or "")
        settings = a.get("settings") or {}
        ana = analyze_expression(expr, field_map, settings)
        pnl = a.get("pnl") or []

        # 4Y daily-return correlation vs all ACTIVE alphas
        corrs: dict[str, float] = {}
        max_corr: float | None = None
        if pnl:
            for act_id in active_ids:
                if act_id == aid:
                    continue
                c = returns.corr(aid, act_id)
                if c is not None:
                    c = round(c, 4)
                    corrs[act_id] = c
                    if max_corr is None or abs(c) > abs(max_corr):
                        max_corr = c

        qrec = quick_by_alpha_id.get(aid)
        sh = a.get("sharpe")
        fit = a.get("fitness")
        to = a.get("turnover")
        margin = a.get("margin")
        margin_bps = round(margin * 10000, 1) if isinstance(margin, (int, float)) else None
        status = str(a.get("status") or "UNSUBMITTED")
        fails = core.failed_checks(a)
        is_passing = status == "ACTIVE" or fails == [] or bool(
            fails is None
            and (
                isinstance(sh, (int, float))
                and sh >= 1.25
                and isinstance(fit, (int, float))
                and fit >= 1.0
                and isinstance(to, (int, float))
                and 0.01 <= to <= 0.70
                and not (qrec and qrec.get("failed_checks"))
            )
        )

        err_tags, auto_diags = classify_error_tags(a, max_corr, qrec)
        corr_state = core.corr_state(aid, db_raw, returns, rules)[0]
        stuck_auto = build_stuck_auto(a, is_passing, err_tags, max_corr, corr_state)
        core_formula_zh = build_core_formula_zh(expr)
        note_entry = (notes_doc.get("alphas") or {}).get(aid) or {}

        primary_ds = ana["datasets"][0] if len(ana["datasets"]) == 1 else (
            "multi:" + "+".join(ana["datasets"]) if ana["datasets"] else "unknown"
        )
        primary_cat = ana["categories"][0] if ana["categories"] else "other"

        # Update field & dataset coverage stats
        for fid in ana["fields"]:
            fu = field_usage[fid]
            fu["tested"] += 1
            if status == "ACTIVE":
                fu["active"] += 1
            if is_passing:
                fu["passing"] += 1
            if isinstance(sh, (int, float)) and (fu["best_sharpe"] is None or sh > fu["best_sharpe"]):
                fu["best_sharpe"] = round(sh, 2)
            fu["alpha_ids"].append(aid)

            fds = field_map[fid]["ds"]
            ds_alpha_stats[fds]["tested_fields"].add(fid)
            if status == "ACTIVE":
                ds_alpha_stats[fds]["active_fields"].add(fid)

        for dsid in ana["datasets"]:
            st = ds_alpha_stats[dsid]
            st["tested_alphas"] += 1
            if status == "ACTIVE":
                st["active_alphas"] += 1
            if is_passing:
                st["passing_alphas"] += 1
            if isinstance(sh, (int, float)) and (st["best_sharpe"] is None or sh > st["best_sharpe"]):
                st["best_sharpe"] = round(sh, 2)
            if isinstance(fit, (int, float)) and (st["best_fitness"] is None or fit > st["best_fitness"]):
                st["best_fitness"] = round(fit, 2)
                st["best_alpha_id"] = aid

        raw_dc = a.get("date_created") or a.get("date_submitted") or (qrec.get("timestamp") if qrec else None)
        bjt_date = ""
        bjt_time = ""
        bjt_datetime = ""
        et_date = ""
        et_time = ""
        ts_epoch = 0.0
        if raw_dc:
            try:
                dt_obj = datetime.fromisoformat(str(raw_dc).replace("Z", "+00:00"))
                dt_bjt = dt_obj.astimezone(BJT_TZ)
                dt_et = dt_obj.astimezone(ET_TZ)
                bjt_date = dt_bjt.date().isoformat()
                bjt_time = dt_bjt.strftime("%H:%M")
                bjt_datetime = dt_bjt.strftime("%m-%d %H:%M")
                et_date = dt_et.date().isoformat()
                et_time = dt_et.strftime("%H:%M")
                ts_epoch = dt_obj.timestamp()
                streak_dates.add(et_date)
            except ValueError:
                pass

        alphas_out.append(
            {
                "id": aid,
                "url": f"https://platform.worldquantbrain.com/alpha/{aid}",
                "status": status,
                "grade": a.get("grade") or ("ACTIVE" if status == "ACTIVE" else "—"),
                "single_dataset": bool(a.get("single_dataset", len(ana["datasets"]) == 1)),
                "is_passing": is_passing,
                "bjt_date": bjt_date,
                "bjt_time": bjt_time,
                "bjt_datetime": bjt_datetime,
                "et_date": et_date,
                "et_time": et_time,
                "ts_epoch": ts_epoch,
                "dataset": primary_ds,
                "datasets": ana["datasets"],
                "category": primary_cat,
                "expression": expr,
                "core_formula_zh": core_formula_zh,
                "stuck_auto": stuck_auto,
                "settings": {
                    "region": settings.get("region", "USA"),
                    "universe": settings.get("universe", "TOP3000"),
                    "delay": settings.get("delay", 1),
                    "decay": settings.get("decay", 0),
                    "neutralization": settings.get("neutralization", "NONE"),
                    "truncation": settings.get("truncation", 0.08),
                    "nanHandling": settings.get("nanHandling", "OFF"),
                    "startDate": settings.get("startDate", "2019-01-01"),
                    "endDate": settings.get("endDate", "2023-12-31"),
                },
                "sharpe": sh,
                "train_sharpe": a.get("train_sharpe"),
                "test_sharpe": a.get("test_sharpe"),
                "fitness": fit,
                "returns": a.get("returns"),
                "turnover": to,
                "drawdown": a.get("drawdown"),
                "margin_bps": margin_bps,
                "long_count": a.get("long_count"),
                "short_count": a.get("short_count"),
                "corrs": corrs,
                "max_corr": max_corr,
                "corr_state": corr_state,
                "pnl_series": downsample_pnl(pnl, 150) if pnl else [],
                "analysis": ana,
                "error_tags": err_tags,
                "auto_diags": auto_diags,
                "note": note_entry,
            }
        )

    # Sort alphas: ACTIVE first (by fitness desc), then passing (by fitness desc), then rest (by sharpe desc)
    def _alpha_sort_key(x: dict[str, Any]):
        tier = 0 if x["status"] == "ACTIVE" else (1 if x["is_passing"] else 2)
        return (tier, -(x["fitness"] if isinstance(x["fitness"], (int, float)) else -99), -(x["sharpe"] if isinstance(x["sharpe"], (int, float)) else -99))

    alphas_out.sort(key=_alpha_sort_key)

    # 5. Pairwise 4Y daily-return correlation matrix for ACTIVE + top passing UNSUBMITTED with PnL
    matrix_candidates = [a for a in alphas_out if a["status"] == "ACTIVE" and a["pnl_series"]]
    extra_passing = [
        a
        for a in alphas_out
        if a["status"] != "ACTIVE" and a["is_passing"] and a["pnl_series"]
    ][:6]
    matrix_alphas = matrix_candidates + extra_passing
    matrix_ids = [a["id"] for a in matrix_alphas]
    corr_matrix: list[list[float | None]] = []
    for id_a in matrix_ids:
        row: list[float | None] = []
        for id_b in matrix_ids:
            if id_a == id_b:
                row.append(1.0)
            else:
                c = returns.corr(id_a, id_b)
                row.append(round(c, 4) if c is not None else None)
        corr_matrix.append(row)

    # Max active pairwise correlation
    max_active_pair_corr = 0.0
    max_active_pair: list[str] = []
    for i in range(len(active_ids)):
        for j in range(i + 1, len(active_ids)):
            c = returns.corr(active_ids[i], active_ids[j])
            if c is not None and abs(c) > abs(max_active_pair_corr):
                max_active_pair_corr = round(c, 4)
                max_active_pair = [active_ids[i], active_ids[j]]

    # 6. Pyramid summary
    pyramids_out: list[dict[str, Any]] = []
    for cat_id, info in PYRAMID_USA_D1.items():
        cat_alphas = [a for a in alphas_out if a["category"] == cat_id]
        cat_active = [a for a in cat_alphas if a["status"] == "ACTIVE"]
        cat_passing = [a for a in cat_alphas if a["is_passing"]]
        cat_ds = [ds for ds, c in ds_cat_map.items() if c == cat_id]
        pyramids_out.append(
            {
                "id": cat_id,
                "name": info["name"],
                "zh": info["zh"],
                "multiplier": info["multiplier"],
                "active_count": len(cat_active),
                "passing_count": len(cat_passing),
                "tested_count": len(cat_alphas),
                "datasets": sorted(cat_ds),
            }
        )
    pyramids_out.sort(key=lambda x: (-x["multiplier"], -x["active_count"], x["id"]))

    # 7. Dataset summary list
    datasets_out: list[dict[str, Any]] = []
    for ds_id, total_f in ds_field_counts.items():
        cat = ds_cat_map[ds_id]
        st = ds_alpha_stats[ds_id]
        datasets_out.append(
            {
                "id": ds_id,
                "name": ds_name_map.get(ds_id, ds_id),
                "zh": DATASET_META_ZH.get(ds_id, {}).get("zh", ds_name_map.get(ds_id, ds_id)),
                "category": cat,
                "multiplier": PYRAMID_USA_D1.get(cat, {}).get("multiplier", 1.0),
                "total_fields": total_f,
                "avg_coverage": round(ds_cov_sum[ds_id] / max(total_f, 1), 3),
                "tested_fields": len(st["tested_fields"]),
                "active_fields": len(st["active_fields"]),
                "queued_fields": len(queued_ds_fields[ds_id]),
                "tested_alphas": st["tested_alphas"],
                "active_alphas": st["active_alphas"],
                "passing_alphas": st["passing_alphas"],
                "best_sharpe": st["best_sharpe"],
                "best_fitness": st["best_fitness"],
                "best_alpha_id": st["best_alpha_id"],
            }
        )
    datasets_out.sort(
        key=lambda x: (-x["active_alphas"], -x["tested_alphas"], -x["multiplier"], -x["total_fields"])
    )

    # 8. Field usage compact map (only for fields that are tested / active / queued / noted)
    field_status_map: dict[str, dict[str, Any]] = {}
    all_special_fields = (
        set(field_usage.keys())
        | queued_fields
        | set((notes_doc.get("fields") or {}).keys())
    )
    for fid in all_special_fields:
        fu = field_usage.get(fid)
        field_status_map[fid] = {
            "tested": fu["tested"] if fu else 0,
            "active": fu["active"] if fu else 0,
            "passing": fu["passing"] if fu else 0,
            "queued": fid in queued_fields,
            "best_sharpe": fu["best_sharpe"] if fu else None,
            "alpha_ids": (fu["alpha_ids"] if fu else [])[:12],
            "note": (notes_doc.get("fields") or {}).get(fid, ""),
        }

    # 9. Formal submission log (`submit_alpha`), merged from alpha_db + daily streak sync
    submissions_by_id: dict[str, dict[str, Any]] = {}
    for rec in ((state_doc.get("submissions") or {}).get("items") or []):
        if rec.get("id") and rec.get("date_submitted"):
            submissions_by_id[rec["id"]] = dict(rec)
    for aid, a in alphas_dict.items():
        if a.get("date_submitted"):
            prev = submissions_by_id.get(aid, {})
            submissions_by_id[aid] = {
                **prev,
                "id": aid,
                "status": a.get("status") or prev.get("status"),
                "date_submitted": a["date_submitted"],
                "sharpe": a.get("sharpe", prev.get("sharpe")),
                "fitness": a.get("fitness", prev.get("fitness")),
            }
    submissions_out: list[dict[str, Any]] = []
    for rec in submissions_by_id.values():
        try:
            ts = datetime.fromisoformat(str(rec["date_submitted"]).replace("Z", "+00:00"))
        except ValueError:
            continue
        ts_et, ts_bjt = ts.astimezone(ET_TZ), ts.astimezone(BJT_TZ)
        submissions_out.append(
            {
                "id": rec["id"],
                "status": rec.get("status"),
                "sharpe": rec.get("sharpe"),
                "fitness": rec.get("fitness"),
                "et_date": ts_et.date().isoformat(),
                "et_time": ts_et.strftime("%m-%d %H:%M"),
                "bjt_time": ts_bjt.strftime("%m-%d %H:%M"),
                "_sort": ts.timestamp(),
            }
        )
    submissions_out.sort(key=lambda r: r["_sort"], reverse=True)
    for rec in submissions_out:
        del rec["_sort"]
    submissions_synced_at = max(
        filter(None, [db_raw.get("last_update"), (state_doc.get("submissions") or {}).get("synced_at")]),
        key=lambda t: datetime.fromisoformat(str(t).replace("Z", "+00:00")),
        default=None,
    )
    submissions_synced_bjt = (
        datetime.fromisoformat(str(submissions_synced_at).replace("Z", "+00:00"))
        .astimezone(BJT_TZ)
        .strftime("%m-%d %H:%M")
        if submissions_synced_at
        else None
    )

    # 10. Streak computation
    now_et = datetime.now(ET_TZ)
    now_bjt = datetime.now(BJT_TZ)
    today_et = now_et.date().isoformat()
    today_bjt = now_bjt.date().isoformat()
    sorted_dates = sorted(streak_dates)

    # Compute current streak ending today_et or yesterday_et
    from datetime import date, timedelta

    date_set = {date.fromisoformat(d) for d in sorted_dates}
    cur_day = now_et.date()
    streak_days = 0
    if cur_day in date_set:
        d = cur_day
        while d in date_set:
            streak_days += 1
            d -= timedelta(days=1)
    elif (cur_day - timedelta(days=1)) in date_set:
        d = cur_day - timedelta(days=1)
        while d in date_set:
            streak_days += 1
            d -= timedelta(days=1)

    skill_parsed = parse_skill_md(SKILL_MD_PATH, JOURNAL_PATH)
    usable_pool_count = sum(
        1 for a in alphas_out
        if a["status"] != "ACTIVE" and a["is_passing"] and a["corr_state"] in ("clean", "exempt")
    )

    # 11. Stockpile counted by independent signal instead of by parameter variant
    stock = core.build_stockpile(db_raw, returns, rules)
    stock_out = {
        "raw_count": stock.raw_count,
        "strong_count": len(stock.strong),
        "rejected": {k: len(v) for k, v in stock.rejected.items()},
        "clusters": [
            {"main": c.main, "state": c.state, "weak": c.weak, "last_year": c.last_year, "backups": c.backups}
            for c in stock.clusters
        ],
    }

    return {
        "stockpile": stock_out,
        "meta": {
            "generated_at_bjt": now_bjt.strftime("%Y-%m-%d %H:%M:%S %Z"),
            "generated_at_et": now_et.strftime("%Y-%m-%d %H:%M %Z"),
            "today_et": today_et,
            "today_bjt": today_bjt,
            "alpha_db_last_update": db_raw.get("last_update"),
            "total_alphas": len(alphas_out),
            "active_count": len(active_ids),
            "passing_count": sum(1 for a in alphas_out if a["is_passing"]),
            "usable_pool_count": usable_pool_count,
            "total_fields": len(compact_fields),
            "explored_datasets": sum(1 for d in datasets_out if d["tested_alphas"] > 0),
            "total_datasets": len(datasets_out),
            "max_active_pair_corr": max_active_pair_corr,
            "max_active_pair": max_active_pair,
            "streak_days": streak_days,
            "today_et_done": cur_day in date_set,
            "submissions_synced_bjt": submissions_synced_bjt,
        },
        "submissions": submissions_out,
        "pyramids": pyramids_out,
        "datasets": datasets_out,
        "alphas": alphas_out,
        "corr_matrix": {
            "ids": matrix_ids,
            "meta": [
                {
                    "id": a["id"],
                    "status": a["status"],
                    "dataset": a["dataset"],
                    "sharpe": a["sharpe"],
                    "fitness": a["fitness"],
                }
                for a in matrix_alphas
            ],
            "values": corr_matrix,
        },
        "fields": compact_fields,
        "field_status": field_status_map,
        "operators": OPERATOR_DOCS,
        "groups": GROUP_TOKENS,
        "queue": queue_items,
        "streak_dates": sorted_dates,
        "recent_runs": (state_doc.get("runs") or [])[-30:][::-1],
        "skill": skill_parsed,
        "mining_playbooks": playbooks_doc,
        "glossary": glossary_doc.get("glossary") or [],
        "playbook_plain": glossary_doc.get("playbook_plain") or {"templates": [], "diagnostics": [], "rules": []},
        "seed_notes": {
            "alphas": notes_doc.get("alphas") or {},
            "fields": notes_doc.get("fields") or {},
        },
    }


# ---------------------------------------------------------------------------
# HTML Template (Warm Oat-Cream Light + Soft Warm-Charcoal Night, Zero CDN)
# ---------------------------------------------------------------------------
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="cream">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>WQ BRAIN Alpha 研究驾驶舱</title>
<script>
(function(){
  try {
    var m = localStorage.getItem("wq_brain_dashboard_theme_mode_v2") || "auto";
    var h = new Date().getHours();
    var t = (m === "night" || m === "cream") ? m : ((h >= 18 || h < 7) ? "night" : "cream");
    document.documentElement.setAttribute("data-theme", t);
  } catch (e) {}
})();
</script>
<style>
  :root { --fs: 1.05; --sidebar-w: 256px; }
  :root, [data-theme="cream"] {
    --bg: #F3EEE3;
    --bg-elev: #FAF7F0;
    --bg-sub: #ECE5D7;
    --bg-code: #EFE8DA;
    --border: #DDD4C3;
    --border-strong: #CBBFA9;
    --text: #2A251F;
    --text-2: #544C42;
    --text-3: #6E6558;
    --sage: #2D6E4E;
    --sage-bg: #E1EFE7;
    --rust: #B54733;
    --rust-bg: #F5E1DC;
    --amber: #9E6816;
    --amber-bg: #F6EBD5;
    --slate: #355876;
    --slate-bg: #E2ECF4;
    --plum: #704269;
    --plum-bg: #EFE4EE;
    --br-0: #7A6244;
    --br-1: #587470;
    --br-2: #8C5E65;
    --scope-bg: rgba(60, 94, 75, 0.10);
    --scope-ring: rgba(60, 94, 75, 0.35);
    --pair-bg: rgba(60, 94, 75, 0.22);
    --accent: #3C5E4B;
    --accent-hover: #2C4A3A;
    --shadow: 0 2px 10px rgba(42, 37, 31, 0.05);
    --shadow-lg: 0 12px 32px rgba(42, 37, 31, 0.14);
  }
  [data-theme="night"] {
    --bg: #191714;
    --bg-elev: #221F1B;
    --bg-sub: #2B2722;
    --bg-code: #27231E;
    --border: #3A342C;
    --border-strong: #4F473C;
    --text: #ECE5D8;
    --text-2: #C4BBAC;
    --text-3: #A0978A;
    --sage: #67BC8F;
    --sage-bg: #1E3328;
    --rust: #E5816C;
    --rust-bg: #3A221D;
    --amber: #E2AC55;
    --amber-bg: #382D1A;
    --slate: #7FB0DA;
    --slate-bg: #1E2D3A;
    --plum: #CC9AC4;
    --plum-bg: #332431;
    --br-0: #CDB491;
    --br-1: #9EC4BE;
    --br-2: #D6A6AC;
    --scope-bg: rgba(103, 188, 143, 0.10);
    --scope-ring: rgba(103, 188, 143, 0.35);
    --pair-bg: rgba(103, 188, 143, 0.25);
    --accent: #67BC8F;
    --accent-hover: #7ED0A4;
    --shadow: 0 2px 12px rgba(0, 0, 0, 0.28);
    --shadow-lg: 0 14px 36px rgba(0, 0, 0, 0.55);
  }

  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Inter", system-ui, sans-serif;
    font-size: calc(14px * var(--fs));
    line-height: 1.6;
    -webkit-font-smoothing: antialiased;
  }
  .num { font-variant-numeric: tabular-nums; }
  .mono { font-family: "JetBrains Mono", "SF Mono", Menlo, Monaco, Consolas, monospace; }
  a { color: var(--slate); text-decoration: none; }
  a:hover { text-decoration: underline; }

  /* ===== APP SHELL: LEFT SIDEBAR + RIGHT STAGE ===== */
  .app-shell {
    display: flex; min-height: 100vh; width: 100%;
  }
  .sidebar {
    width: var(--sidebar-w); flex: none;
    position: sticky; top: 0; height: 100vh;
    background: var(--bg-elev);
    border-right: 1px solid var(--border);
    display: flex; flex-direction: column;
    z-index: 45;
    transition: width 0.18s ease, transform 0.2s ease;
  }
  .sidebar-head {
    padding: 15px 14px 10px;
    border-bottom: 1px solid var(--border);
  }
  .brand-row {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
  }
  .brand-title {
    display: inline-flex; align-items: center; gap: 8px;
    font-weight: 800; font-size: calc(14.5px * var(--fs)); letter-spacing: 0.2px;
  }
  .brand-dot {
    width: 8px; height: 8px; border-radius: 50%; flex: none;
    background: var(--sage); box-shadow: 0 0 0 3px var(--sage-bg);
  }
  .est-status-box {
    margin-top: 9px; padding: 7px 9px; border-radius: 9px;
    background: var(--bg-sub); border: 1px solid var(--border);
    font-size: calc(11.75px * var(--fs)); line-height: 1.45; color: var(--text-2);
  }
  .est-status-box.yes {
    background: var(--sage-bg); color: var(--sage);
    border-color: color-mix(in srgb, var(--sage) 38%, transparent);
  }
  .est-status-box a { color: inherit; font-weight: 700; text-decoration: underline; }

  /* Sidebar Global Search */
  .sb-search-wrap {
    padding: 10px 12px 6px; position: relative;
  }
  .sb-search-wrap input {
    width: 100%; padding: 7px 10px 7px 30px; border-radius: 9px;
    background: var(--bg); border: 1px solid var(--border-strong);
    font-size: calc(12.5px * var(--fs)); color: var(--text);
  }
  .sb-search-ico {
    position: absolute; left: 21px; top: 17px; font-size: calc(12.5px * var(--fs));
    color: var(--text-3); pointer-events: none;
  }
  .sb-search-pop {
    position: absolute; left: 12px; right: 12px; top: calc(100% + 2px);
    width: min(440px, calc(100vw - 24px));
    max-height: 70vh; overflow-y: auto; z-index: 65;
    background: var(--bg-elev); border: 1px solid var(--border-strong);
    border-radius: 11px; box-shadow: var(--shadow-lg); padding: 8px;
    display: none;
  }
  .sb-search-pop.open { display: block; }
  .sb-sr-group { font-size: calc(11px * var(--fs)); font-weight: 700; color: var(--text-3); padding: 4px 6px; text-transform: uppercase; }
  .sb-sr-item {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 7px 8px; border-radius: 7px; cursor: pointer;
    font-size: calc(12.25px * var(--fs));
  }
  .sb-sr-item:hover { background: var(--bg-sub); }
  .sb-sr-sub { font-size: calc(11.25px * var(--fs)); color: var(--text-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

  /* Sidebar Navigation */
  .sb-nav {
    flex: 1; overflow-y: auto; padding: 6px 10px 12px;
    display: flex; flex-direction: column; gap: 2px;
  }
  .sb-sec-label {
    font-size: calc(11px * var(--fs)); font-weight: 750; color: var(--text-3);
    padding: 10px 8px 4px; letter-spacing: 0.4px;
  }
  .nav-btn {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    width: 100%; border: 1px solid transparent; background: transparent; color: var(--text-2);
    padding: 8px 10px; border-radius: 9px; font-family: inherit;
    font-size: calc(13px * var(--fs)); font-weight: 600; cursor: pointer;
    transition: all 0.13s ease; text-align: left;
  }
  .nav-btn:hover { background: var(--bg-sub); color: var(--text); }
  .nav-btn.active {
    background: color-mix(in srgb, var(--sage-bg) 75%, var(--bg-elev));
    color: var(--text); border-color: color-mix(in srgb, var(--sage) 35%, transparent);
    font-weight: 700;
  }
  .nav-btn .nb-left { display: inline-flex; align-items: center; gap: 8px; min-width: 0; }
  .nav-badge {
    font-size: calc(11px * var(--fs)); font-weight: 700; padding: 1px 7px;
    border-radius: 99px; background: var(--bg-sub); color: var(--text-3);
    font-variant-numeric: tabular-nums; flex: none;
  }
  .nav-btn.active .nav-badge { background: var(--sage); color: #FAF7F0; }
  [data-theme="night"] .nav-btn.active .nav-badge { color: #191714; }

  /* Sidebar Footer */
  .sb-foot {
    padding: 10px 12px; border-top: 1px solid var(--border);
    display: flex; flex-direction: column; gap: 7px;
  }
  .sb-foot-row { display: flex; align-items: center; gap: 6px; justify-content: space-between; }
  .sb-meta { font-size: calc(11px * var(--fs)); color: var(--text-3); }

  /* Main Stage */
  .main-stage {
    flex: 1; min-width: 0; padding: 18px 24px 56px;
    max-width: 1460px; margin: 0 auto; width: 100%;
  }
  .mobile-bar {
    display: none; position: sticky; top: 0; z-index: 40;
    background: var(--bg-elev); border-bottom: 1px solid var(--border);
    padding: 10px 14px; align-items: center; justify-content: space-between; gap: 10px;
  }
  .sb-backdrop {
    display: none; position: fixed; inset: 0; background: rgba(20,17,14,0.45); z-index: 44;
  }
  @media (max-width: 980px) {
    .mobile-bar { display: flex; }
    .sidebar {
      position: fixed; left: 0; top: 0; bottom: 0;
      transform: translateX(-105%); box-shadow: var(--shadow-lg);
    }
    .sidebar.mobile-open { transform: translateX(0); }
    .sb-backdrop.open { display: block; }
    .main-stage { padding: 14px 14px 48px; }
  }

  .view { display: none; }
  .view.active { display: block; animation: fadeIn 0.16s ease; }
  @keyframes fadeIn { from { opacity: 0; transform: translateY(3px); } to { opacity: 1; transform: none; } }

  /* Controls & Buttons */
  .fs-ctl {
    display: inline-flex; align-items: center; border: 1px solid var(--border);
    border-radius: 8px; background: var(--bg); overflow: hidden;
  }
  .fs-ctl button {
    border: none; background: transparent; color: var(--text-2); cursor: pointer; font-family: inherit;
    padding: 3px 8px; font-size: calc(12px * var(--fs)); font-weight: 700;
  }
  .fs-ctl button:hover { background: var(--bg-sub); color: var(--text); }
  #fsLabel {
    min-width: 40px; text-align: center; color: var(--text-2); font-weight: 600;
    font-size: calc(11.5px * var(--fs)); border-left: 1px solid var(--border); border-right: 1px solid var(--border);
    padding: 3px 4px;
  }
  .menu { position: relative; }
  .menu > summary { list-style: none; }
  .menu > summary::-webkit-details-marker { display: none; }
  .menu-pop {
    position: absolute; left: 0; bottom: calc(100% + 6px); z-index: 70; min-width: 215px;
    background: var(--bg-elev); border: 1px solid var(--border-strong); border-radius: 10px;
    box-shadow: var(--shadow-lg); padding: 5px; display: flex; flex-direction: column;
  }
  .menu-item {
    display: flex; flex-direction: column; align-items: flex-start; gap: 1px; text-align: left;
    border: none; background: transparent; color: var(--text); cursor: pointer; font-family: inherit;
    padding: 7px 10px; border-radius: 7px; font-size: calc(12.5px * var(--fs)); font-weight: 600;
  }
  .menu-item:hover { background: var(--bg-sub); }
  .menu-item small { font-size: calc(11px * var(--fs)); color: var(--text-3); font-weight: 500; }

  .btn {
    border: 1px solid var(--border); background: var(--bg-elev); color: var(--text);
    padding: 5px 10px; border-radius: 8px; font-size: calc(12.25px * var(--fs)); font-weight: 600;
    cursor: pointer; transition: all 0.14s; display: inline-flex; align-items: center; gap: 5px;
    font-family: inherit; white-space: nowrap;
  }
  .btn:hover { border-color: var(--border-strong); background: var(--bg-sub); }
  .btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .btn-primary { background: var(--accent); color: #FAF7F0; border-color: transparent; }
  [data-theme="night"] .btn-primary { color: #191714; }
  .btn-primary:hover { background: var(--accent-hover); }
  .btn-sm { padding: 3px 8px; font-size: calc(11.75px * var(--fs)); }

  /* Cards & Grids */
  .grid-5 { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 11px; }
  .grid-4 { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 11px; }
  .grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
  .grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
  .grid-2.overview-main { grid-template-columns: minmax(0, 1.45fr) minmax(0, 1fr); }
  @media (max-width: 1320px) { .grid-2.overview-main { grid-template-columns: 1fr; } }
  @media (max-width: 1120px) {
    .grid-5 { grid-template-columns: repeat(2, 1fr); }
    .grid-4 { grid-template-columns: repeat(2, 1fr); }
    .grid-3 { grid-template-columns: repeat(2, 1fr); }
    .grid-2 { grid-template-columns: 1fr; }
  }
  @media (max-width: 640px) {
    .grid-4, .grid-3 { grid-template-columns: 1fr; }
  }

  .card {
    background: var(--bg-elev);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 15px 17px;
    box-shadow: var(--shadow);
  }
  .card-title {
    font-size: calc(14px * var(--fs)); font-weight: 750; margin: 0 0 11px;
    display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  }
  .card-sub { font-size: calc(12px * var(--fs)); color: var(--text-3); font-weight: 500; }
  .section-gap { margin-top: 14px; }

  .kpi-label { font-size: calc(12px * var(--fs)); color: var(--text-2); margin-bottom: 3px; }
  .kpi-val { font-size: calc(23px * var(--fs)); font-weight: 800; letter-spacing: -0.4px; line-height: 1.2; }
  .kpi-foot { font-size: calc(11.75px * var(--fs)); color: var(--text-3); margin-top: 4px; }

  /* Pills & Date Badges */
  .pill {
    display: inline-flex; align-items: center; gap: 4px;
    padding: 2px 8px; border-radius: 99px; font-size: calc(11.5px * var(--fs)); font-weight: 650;
    background: var(--bg-sub); color: var(--text-2); border: 1px solid transparent;
    white-space: nowrap;
  }
  .pill-sage { background: var(--sage-bg); color: var(--sage); }
  .pill-rust { background: var(--rust-bg); color: var(--rust); }
  .pill-amber { background: var(--amber-bg); color: var(--amber); }
  .pill-slate { background: var(--slate-bg); color: var(--slate); }
  .pill-plum { background: var(--plum-bg); color: var(--plum); }
  .date-badge {
    display: inline-flex; align-items: center; gap: 3px;
    padding: 2px 8px; border-radius: 99px; font-size: calc(11.5px * var(--fs)); font-weight: 700;
    background: var(--bg-sub); color: var(--text-2); border: 1px solid var(--border);
    cursor: pointer; transition: all 0.13s; white-space: nowrap;
  }
  .date-badge:hover { border-color: var(--accent); color: var(--accent); }
  .date-badge.is-today {
    background: var(--sage-bg); color: var(--sage);
    border-color: color-mix(in srgb, var(--sage) 45%, transparent);
  }

  /* Tables */
  .table-wrap { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: calc(12.75px * var(--fs)); }
  th {
    text-align: left; padding: 7px 9px; font-size: calc(11.75px * var(--fs)); font-weight: 700;
    color: var(--text-2); border-bottom: 1px solid var(--border-strong);
    background: var(--bg-sub); white-space: nowrap;
  }
  td { padding: 8px 9px; border-bottom: 1px solid var(--border); vertical-align: middle; }
  tr:hover td { background: color-mix(in srgb, var(--bg-sub) 55%, transparent); }
  th.r, td.r { text-align: right; }

  /* Inputs & Chips */
  .toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 11px; }
  input[type="text"], input[type="search"], select, textarea {
    background: var(--bg); color: var(--text);
    border: 1px solid var(--border-strong); border-radius: 8px;
    padding: 6px 10px; font-size: calc(12.75px * var(--fs)); font-family: inherit;
    outline: none; transition: border-color 0.15s;
  }
  input:focus, select:focus, textarea:focus { border-color: var(--accent); }
  textarea { width: 100%; resize: vertical; min-height: 72px; line-height: 1.5; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .chip {
    padding: 4px 10px; border-radius: 99px; font-size: calc(12px * var(--fs)); font-weight: 600;
    border: 1px solid var(--border); background: var(--bg); color: var(--text-2);
    cursor: pointer; transition: all 0.13s; font-family: inherit;
  }
  .chip:hover { border-color: var(--border-strong); color: var(--text); }
  .chip.active { background: var(--accent); color: #FAF7F0; border-color: transparent; }
  [data-theme="night"] .chip.active { color: #191714; }

  /* ===== 28-DAY INTERACTIVE RESEARCH CALENDAR ===== */
  .cal-grid {
    display: grid; grid-template-columns: repeat(14, minmax(0, 1fr)); gap: 6px;
  }
  @media (max-width: 1180px) { .cal-grid { grid-template-columns: repeat(7, minmax(0, 1fr)); } }
  .cal-day {
    position: relative;
    border: 1px solid var(--border); border-radius: 9px;
    padding: 7px 4px 6px; text-align: center;
    background: var(--bg); color: var(--text-3);
    cursor: pointer; transition: all 0.13s ease;
    display: flex; flex-direction: column; align-items: center; gap: 2px;
    min-height: 68px; justify-content: space-between;
  }
  .cal-day:hover { border-color: var(--border-strong); transform: translateY(-1px); }
  .cal-day.done {
    background: color-mix(in srgb, var(--sage-bg) 72%, var(--bg));
    color: var(--sage);
    border-color: color-mix(in srgb, var(--sage) 42%, transparent);
  }
  .cal-day.is-today-bjt {
    border-color: var(--amber);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--amber) 40%, transparent);
  }
  .cal-day.selected {
    outline: 2.5px solid var(--accent);
    outline-offset: 1px;
    box-shadow: var(--shadow);
  }
  .cal-date { font-size: calc(11.5px * var(--fs)); font-weight: 700; line-height: 1.2; }
  .cal-today-tag {
    font-size: calc(9.5px * var(--fs)); padding: 0 3px; border-radius: 4px;
    background: var(--amber-bg); color: var(--amber); font-weight: 800; margin-left: 2px;
  }
  .cal-mid { font-size: calc(12px * var(--fs)); font-weight: 800; line-height: 1; min-height: 1.1em; }
  .cal-mid.has-sub { color: var(--accent); }
  .cal-mid.empty { opacity: 0.45; }
  .cal-runs {
    font-size: calc(10.25px * var(--fs)); font-weight: 700; line-height: 1.2;
    padding: 1px 5px; border-radius: 99px; white-space: nowrap;
  }
  .cal-runs.has-pass { background: var(--sage); color: #FAF7F0; }
  [data-theme="night"] .cal-runs.has-pass { color: #191714; }
  .cal-runs.has-run { background: var(--bg-sub); color: var(--text-2); border: 1px solid var(--border); }
  .cal-runs.empty { opacity: 0; }

  /* Daily Run Row Cards */
  .day-header-bar {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    flex-wrap: wrap; margin: 16px 0 12px;
  }
  .day-title { font-size: calc(17px * var(--fs)); font-weight: 800; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .alpha-row-list { display: flex; flex-direction: column; gap: 8px; }
  .alpha-row {
    border: 1px solid var(--border); background: var(--bg);
    border-radius: 10px; padding: 11px 13px; cursor: pointer;
    transition: all 0.13s;
    display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(240px, 0.95fr); gap: 10px 14px;
    align-items: center;
  }
  @media (max-width: 900px) { .alpha-row { grid-template-columns: 1fr; } }
  .alpha-row:hover { border-color: var(--accent); background: color-mix(in srgb, var(--bg-elev) 70%, var(--bg)); }
  .alpha-row.tier-pass { border-left: 4px solid var(--sage); }
  .alpha-row.tier-good { border-left: 4px solid var(--amber); }
  .alpha-row.tier-fail { border-left: 4px solid var(--border-strong); opacity: 0.9; }
  .ar-metrics {
    display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 6px; text-align: right;
  }
  .ar-m .k { display: block; font-size: calc(10.5px * var(--fs)); color: var(--text-3); }
  .ar-m .v { font-size: calc(12.75px * var(--fs)); font-weight: 750; }
  .divider-label {
    display: flex; align-items: center; gap: 10px; margin: 14px 0 8px;
    font-size: calc(12px * var(--fs)); font-weight: 700; color: var(--text-3);
  }
  .divider-label::after { content: ""; flex: 1; height: 1px; background: var(--border); }

  /* ===== SLIDE-OVER EXPRESSION INSPECTOR DRAWER ===== */
  .drawer-backdrop {
    position: fixed; inset: 0; background: rgba(20, 17, 14, 0.45);
    z-index: 70; opacity: 0; pointer-events: none; transition: opacity 0.18s ease;
  }
  .drawer-backdrop.open { opacity: 1; pointer-events: auto; }
  .drawer {
    position: fixed; top: 0; right: 0; bottom: 0; z-index: 72;
    width: min(880px, 95vw);
    background: var(--bg);
    border-left: 1px solid var(--border-strong);
    box-shadow: var(--shadow-lg);
    transform: translateX(102%);
    transition: transform 0.22s cubic-bezier(0.22, 1, 0.36, 1);
    display: flex; flex-direction: column;
  }
  .drawer.open { transform: translateX(0); }
  .drawer-top {
    padding: 13px 18px; background: var(--bg-elev);
    border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  }
  .drawer-body {
    flex: 1; overflow-y: auto; padding: 16px 18px 36px;
    display: flex; flex-direction: column; gap: 14px;
  }

  /* Sub-tabs inside Toolbox */
  .subtabs {
    display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 14px;
    border-bottom: 1px solid var(--border); padding-bottom: 10px;
  }
  .subtab-btn {
    border: 1px solid var(--border); background: var(--bg-elev); color: var(--text-2);
    padding: 6px 13px; border-radius: 9px; font-family: inherit;
    font-size: calc(12.75px * var(--fs)); font-weight: 650; cursor: pointer;
    transition: all 0.13s;
  }
  .subtab-btn:hover { border-color: var(--border-strong); color: var(--text); }
  .subtab-btn.active { background: var(--accent); color: #FAF7F0; border-color: transparent; }
  [data-theme="night"] .subtab-btn.active { color: #191714; }
  .subpane { display: none; }
  .subpane.active { display: block; }

  /* FastExpr Highlighting */
  .code-box {
    background: var(--bg-code);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 14px;
    font-size: calc(12.75px * var(--fs)); line-height: 1.7;
    overflow-x: auto; word-break: break-word;
  }
  .tok-op { color: var(--slate); font-weight: 700; cursor: pointer; border-radius: 3px; }
  .tok-op:hover { background: var(--slate-bg); }
  .tok-field {
    color: var(--plum); font-weight: 700; cursor: pointer; border-radius: 3px;
    border-bottom: 1px dashed color-mix(in srgb, var(--plum) 55%, transparent);
  }
  .tok-field:hover { background: var(--plum-bg); }
  .tok-group { color: var(--amber); font-weight: 600; cursor: pointer; border-radius: 3px; }
  .tok-group:hover { background: var(--amber-bg); }
  .tok-num { color: var(--sage); font-weight: 600; }
  .tok-var { color: var(--text); font-weight: 700; text-decoration: underline dotted var(--text-3); }
  .tok-kw { color: var(--text-2); font-style: italic; }
  .paren { font-weight: 600; border-radius: 3px; }
  .paren[data-d="0"] { color: var(--br-0); }
  .paren[data-d="1"] { color: var(--br-1); }
  .paren[data-d="2"] { color: var(--br-2); }
  .paren.err { color: #FFF; background: var(--rust); padding: 0 2px; }
  .expr-hl .call { border-radius: 4px; transition: background .12s, box-shadow .12s; }
  .expr-hl .call.hot { background: var(--scope-bg); box-shadow: 0 0 0 1px var(--scope-ring); }
  .expr-hl .call.hot > .paren:not(.err) { background: var(--pair-bg); font-weight: 900; }
  .expr-hl .call.hot > .tok-op { text-decoration: underline; text-underline-offset: 3px; }
  .expr-crumb {
    min-height: 1.5em; margin-top: 4px; font-size: calc(11.5px * var(--fs));
    color: var(--text-3); line-height: 1.55;
  }
  .expr-crumb .ec-path { color: var(--text-2); }
  .expr-crumb .ec-hit { color: var(--accent); font-weight: 700; }
  .expr-crumb .ec-err { color: var(--rust); font-weight: 600; }

  .inspector-box {
    margin-top: 9px; padding: 10px 13px; border-radius: 9px;
    background: var(--bg-sub); border: 1px solid var(--border-strong);
    font-size: calc(12.5px * var(--fs));
  }

  /* Step Pipeline */
  .steps-flow { display: flex; flex-direction: column; gap: 9px; }
  .step-card {
    background: var(--bg); border: 1px solid var(--border);
    border-left: 4px solid var(--accent); border-radius: 9px; padding: 9px 12px;
  }
  .step-head { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; flex-wrap: wrap; }
  .step-num {
    font-size: calc(11.5px * var(--fs)); font-weight: 800; padding: 1px 7px; border-radius: 6px;
    background: var(--sage-bg); color: var(--sage);
  }
  .step-code {
    font-size: calc(12px * var(--fs)); color: var(--text-2); background: var(--bg-code);
    padding: 4px 8px; border-radius: 6px; margin: 4px 0; overflow-x: auto;
  }
  .step-detail { font-size: calc(12.25px * var(--fs)); color: var(--text-2); }

  /* Heatmap, Charts & Dataset Cards */
  .hm-table { border-collapse: separate; border-spacing: 3px; width: auto; }
  .hm-table th { background: transparent; border: none; padding: 4px 6px; font-size: calc(11.75px * var(--fs)); }
  .hm-cell {
    width: 62px; height: 38px; text-align: center; border-radius: 6px;
    font-size: calc(12px * var(--fs)); font-weight: 700; cursor: pointer; border: 1px solid transparent;
    transition: transform 0.12s;
  }
  .hm-cell:hover { transform: scale(1.06); border-color: var(--text); }
  .chart-wrap { position: relative; width: 100%; }
  .chart-svg { width: 100%; height: 260px; display: block; }
  .chart-legend { display: flex; flex-wrap: wrap; gap: 7px; margin-bottom: 8px; }
  .legend-chk {
    display: inline-flex; align-items: center; gap: 5px; font-size: calc(12px * var(--fs));
    padding: 3px 8px; border-radius: 99px; background: var(--bg-sub); cursor: pointer;
    border: 1px solid var(--border); user-select: none;
  }
  .legend-dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; }

  .ds-card {
    border: 1px solid var(--border); background: var(--bg);
    border-radius: 10px; padding: 12px 13px; cursor: pointer; transition: all 0.13s;
  }
  .ds-card:hover { border-color: var(--accent); transform: translateY(-1px); }
  .ds-card.active {
    border-color: var(--accent);
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 30%, transparent);
  }
  .ds-card.is-closed {
    background: color-mix(in srgb, var(--rust-bg) 28%, var(--bg));
    border: 1px dashed color-mix(in srgb, var(--rust) 48%, var(--border));
    opacity: 0.84;
  }
  .ds-card.is-closed:hover { opacity: 1; border-color: var(--rust); }
  .ds-closed-note {
    margin-top: 6px; padding: 4px 7px; border-radius: 6px;
    background: color-mix(in srgb, var(--rust-bg) 55%, var(--bg-elev));
    color: var(--rust); font-size: calc(11px * var(--fs)); line-height: 1.4;
  }
  .prog-bar { height: 5px; border-radius: 99px; background: var(--bg-sub); overflow: hidden; margin-top: 6px; }
  .prog-fill { height: 100%; border-radius: 99px; background: var(--sage); }

  /* Plain-Chinese Formula, Bottleneck & Playbook Cards */
  .rac-formula {
    background: var(--bg-sub); border: 1px solid var(--border); border-left: 3px solid var(--plum);
    border-radius: 7px; padding: 6px 9px; font-size: calc(12.25px * var(--fs));
    font-weight: 650; line-height: 1.5; color: var(--text); white-space: pre-line; word-break: break-word;
  }
  .rac-tweak {
    display: inline-flex; align-items: center; gap: 4px; align-self: flex-start;
    padding: 2px 8px; border-radius: 6px; background: var(--amber-bg); color: var(--amber);
    font-size: calc(11.5px * var(--fs)); font-weight: 650;
  }
  .rac-stuck {
    display: flex; align-items: flex-start; gap: 6px; font-size: calc(12px * var(--fs)); line-height: 1.5;
    padding: 6px 9px; border-radius: 7px; background: var(--bg-sub);
    border-left: 3px solid var(--border-strong); color: var(--text);
  }
  .rac-stuck.pass { background: var(--sage-bg); border-left-color: var(--sage); }
  .rac-stuck.warn { background: var(--amber-bg); border-left-color: var(--amber); }
  .rac-stuck.fail { background: var(--rust-bg); border-left-color: var(--rust); }
  .rac-raw-toggle { margin-top: 3px; font-size: calc(11.5px * var(--fs)); color: var(--text-3); }
  .rac-raw-toggle > summary { cursor: pointer; list-style: none; user-select: none; display: inline-flex; align-items: center; gap: 4px; }
  .rac-raw-toggle > summary::-webkit-details-marker { display: none; }
  .rac-raw-toggle > summary::before { content: "▸"; }
  .rac-raw-toggle[open] > summary::before { content: "▾"; }
  .rac-expr {
    margin-top: 5px; background: var(--bg-code); border: 1px solid var(--border); border-radius: 7px;
    padding: 6px 8px; font-size: calc(11.5px * var(--fs)); line-height: 1.5;
    white-space: pre-wrap; overflow-wrap: anywhere; color: var(--text);
  }

  /* Mining Playbooks */
  .mining-step-card {
    background: var(--bg); border: 1px solid var(--border); border-radius: 10px;
    padding: 12px 13px; display: flex; flex-direction: column; gap: 5px;
  }
  .mining-step-num {
    display: inline-flex; align-items: center; justify-content: center;
    width: 22px; height: 22px; border-radius: 6px; font-size: calc(11.75px * var(--fs)); font-weight: 800;
    background: var(--sage-bg); color: var(--sage); flex-shrink: 0;
  }
  .switch-box {
    border-radius: 10px; padding: 11px 13px; border: 1px solid var(--border);
    display: flex; flex-direction: column; gap: 4px; font-size: calc(12.25px * var(--fs));
  }
  .switch-box.green { background: var(--sage-bg); }
  .switch-box.amber { background: var(--amber-bg); }
  .switch-box.red { background: var(--rust-bg); }
  .ds-pill-bar { display: flex; gap: 7px; flex-wrap: wrap; margin-bottom: 12px; }
  .ds-pill-btn {
    border: 1px solid var(--border); background: var(--bg); color: var(--text);
    padding: 6px 11px; border-radius: 9px; cursor: pointer; transition: all 0.14s;
    display: inline-flex; align-items: center; gap: 6px; font-size: calc(12.25px * var(--fs)); font-weight: 650;
  }
  .ds-pill-btn.active { background: var(--sage-bg); border-color: var(--sage); }
  .outline-flow {
    display: flex; flex-wrap: wrap; align-items: center; gap: 6px;
    padding: 9px 11px; border-radius: 9px; background: var(--bg); border: 1px dashed var(--border-strong); margin: 10px 0;
  }
  .outline-node {
    padding: 3px 9px; border-radius: 7px; background: var(--bg-elev);
    border: 1px solid var(--border); font-size: calc(12px * var(--fs)); font-weight: 600;
  }
  .round-timeline { display: flex; flex-direction: column; gap: 12px; }
  .round-card {
    border: 1px solid var(--border); border-left: 4px solid var(--slate);
    border-radius: 10px; background: var(--bg); padding: 12px 14px;
  }
  .round-card.tone-sage { border-left-color: var(--sage); }
  .round-card.tone-amber { border-left-color: var(--amber); }
  .round-card.tone-rust { border-left-color: var(--rust); }
  .round-alpha-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 290px), 1fr));
    gap: 10px; margin: 9px 0;
  }
  .round-alpha-chip {
    background: var(--bg-elev); border: 1px solid var(--border); border-radius: 9px;
    padding: 10px 11px; cursor: pointer; transition: all 0.13s;
    display: flex; flex-direction: column; gap: 7px; min-width: 0;
  }
  .round-alpha-chip:hover { border-color: var(--accent); transform: translateY(-1px); }
  .rac-head { display: flex; align-items: flex-start; gap: 6px; }
  .rac-label { font-size: calc(12.5px * var(--fs)); font-weight: 700; line-height: 1.4; min-width: 0; }
  .rac-code {
    display: inline-block; margin-right: 5px; padding: 0 5px; border-radius: 4px;
    border: 1px solid var(--border-strong); background: var(--bg-sub);
    font-family: "JetBrains Mono", monospace; font-size: calc(10.5px * var(--fs)); font-weight: 700;
  }
  .rac-actions { display: inline-flex; gap: 5px; align-items: center; margin-left: auto; white-space: nowrap; font-size: calc(11.5px * var(--fs)); }
  .rac-metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 5px 8px; }
  .rac-metric .k { display: block; font-size: calc(10.5px * var(--fs)); color: var(--text-3); }
  .rac-metric .v { font-size: calc(12.5px * var(--fs)); font-weight: 700; }
  .v.mt-great { color: var(--sage); background: var(--sage-bg); padding: 0 4px; border-radius: 4px; }
  .v.mt-good { color: var(--sage); }
  .v.mt-warn { color: var(--amber); }
  .v.mt-bad { color: var(--rust); }
  .round-goal { font-size: calc(12.75px * var(--fs)); margin-top: 6px; }
  .round-next {
    margin-top: 8px; padding: 8px 11px; border-radius: 8px;
    background: color-mix(in srgb, var(--sage-bg) 52%, var(--bg-elev));
    border: 1px solid color-mix(in srgb, var(--sage) 28%, var(--border));
    font-size: calc(12.5px * var(--fs));
  }
  .ds-deep-dive, .beginner-box {
    margin-top: 9px; border: 1px solid var(--border); border-radius: 9px;
    background: var(--bg-elev); font-size: calc(12.25px * var(--fs));
  }
  .ds-deep-dive > summary, .beginner-box > summary {
    cursor: pointer; padding: 7px 11px; font-weight: 700; color: var(--slate); list-style: none; user-select: none;
  }
  .ds-deep-dive > summary::-webkit-details-marker, .beginner-box > summary::-webkit-details-marker { display: none; }
  .ds-deep-dive-body, .beginner-body { padding: 2px 12px 12px; color: var(--text-2); }
  .tpl-plain-box {
    margin: 5px 0 7px; padding: 6px 9px; border-radius: 7px;
    background: var(--bg-sub); border: 1px solid var(--border);
    font-size: calc(12px * var(--fs)); color: var(--text-2);
  }

  /* Modals, Popovers & Toast */
  .modal-backdrop {
    position: fixed; inset: 0; background: rgba(20, 17, 14, 0.55);
    display: none; align-items: center; justify-content: center; z-index: 85; padding: 16px;
  }
  .modal-backdrop.open { display: flex; }
  .modal {
    background: var(--bg-elev); border: 1px solid var(--border-strong);
    border-radius: 14px; max-width: 700px; width: 100%; max-height: 85vh;
    overflow-y: auto; padding: 18px 20px; box-shadow: var(--shadow-lg);
  }
  .g-term {
    all: unset; display: inline; cursor: help; font: inherit; color: inherit;
    border-bottom: 1px dotted color-mix(in srgb, var(--slate) 55%, transparent);
    border-radius: 3px; padding: 0 1px;
  }
  .g-term:hover, .g-term.active { background: color-mix(in srgb, var(--slate-bg) 80%, transparent); border-bottom-color: var(--slate); }
  .glossary-popover {
    position: fixed; z-index: 95; width: min(360px, calc(100vw - 24px));
    background: var(--bg-elev); border: 1px solid var(--border-strong);
    border-radius: 12px; padding: 12px 14px; box-shadow: var(--shadow-lg);
    display: none; font-size: calc(12.25px * var(--fs)); line-height: 1.6;
  }
  .glossary-popover.open { display: block; }
  .gp-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 5px; }
  .gp-title { font-weight: 800; font-size: calc(13.5px * var(--fs)); }
  .gp-short { font-weight: 600; margin-bottom: 4px; }
  .gp-detail { color: var(--text-2); font-size: calc(12px * var(--fs)); }
  .gp-example {
    margin-top: 6px; padding: 6px 8px; border-radius: 7px;
    background: var(--bg-sub); border-left: 3px solid var(--sage);
    font-size: calc(11.75px * var(--fs)); color: var(--text-2);
  }
  .glossary-item {
    border: 1px solid var(--border); border-radius: 9px; padding: 10px 12px; background: var(--bg);
    display: flex; flex-direction: column; gap: 4px;
  }
  .toast {
    position: fixed; bottom: 20px; right: 20px; z-index: 99;
    background: var(--text); color: var(--bg-elev);
    padding: 8px 14px; border-radius: 9px; font-size: calc(12.5px * var(--fs)); font-weight: 600;
    opacity: 0; pointer-events: none; transition: opacity 0.2s;
  }
  .toast.show { opacity: 1; }
</style>
</head>
<body>
<div class="mobile-bar">
  <button class="btn btn-sm" id="btnMobileMenu">☰ 导航</button>
  <strong class="brand-title"><span class="brand-dot"></span>WQ BRAIN 研究驾驶舱</strong>
  <button class="btn btn-sm" id="btnMobileTheme">◐ 自动</button>
</div>
<div class="sb-backdrop" id="sbBackdrop"></div>

<div class="app-shell">
  <!-- LEFT SIDEBAR -->
  <aside class="sidebar" id="sidebar">
    <div class="sidebar-head">
      <div class="brand-row">
        <span class="brand-title"><span class="brand-dot"></span>WQ BRAIN 驾驶舱</span>
      </div>
      <div class="est-status-box" id="estStatusBox">加载美东状态...</div>
    </div>

    <div class="sb-search-wrap">
      <span class="sb-search-ico">🔍</span>
      <input type="search" id="globalSearchInp" placeholder="搜 Alpha / 表达式 / 字段..." autocomplete="off" />
      <div class="sb-search-pop" id="globalSearchPop"></div>
    </div>

    <nav class="sb-nav" id="sidebarNav">
      <div class="sb-sec-label">主工作区</div>
      <button class="nav-btn active" data-view="daily">
        <span class="nb-left"><span>📅</span><span>每日研究</span></span>
        <span class="nav-badge" id="badgeDaily">0</span>
      </button>
      <button class="nav-btn" data-view="pool">
        <span class="nb-left"><span>🎯</span><span>候选池</span></span>
        <span class="nav-badge" id="badgePool">0</span>
      </button>
      <button class="nav-btn" data-view="portfolio">
        <span class="nb-left"><span>🏆</span><span>已上线组合</span></span>
        <span class="nav-badge" id="badgeActive">0</span>
      </button>

      <div class="sb-sec-label">小工具</div>
      <button class="nav-btn" data-view="datasets">
        <span class="nb-left"><span>🗺️</span><span>数据集 &amp; 字段地图</span></span>
        <span class="nav-badge" id="badgeFields">0</span>
      </button>
      <button class="nav-btn" data-view="toolbox">
        <span class="nb-left"><span>📕</span><span>错题 &amp; 模板速查</span></span>
        <span class="nav-badge" id="badgeToolbox">0</span>
      </button>
    </nav>

    <div class="sb-foot">
      <div class="sb-foot-row">
        <div class="fs-ctl" title="调整字号">
          <button id="btnFsDown">A−</button>
          <span id="fsLabel" class="num">105%</span>
          <button id="btnFsUp">A+</button>
        </div>
        <button class="btn btn-sm" id="btnGlossary" title="术语大白话词典">📖 词典</button>
        <button class="btn btn-sm" id="btnThemeToggle">◐ 自动</button>
      </div>
      <div class="sb-foot-row">
        <details class="menu" id="notesMenu">
          <summary class="btn btn-sm">📝 笔记 ▾</summary>
          <div class="menu-pop">
            <button class="menu-item" id="btnExportNotes">导出笔记 JSON<small>可用 --merge-notes 回灌本地</small></button>
            <label class="menu-item">导入笔记<small>选择之前导出的 JSON</small>
              <input type="file" id="inputImportNotes" accept=".json" style="display:none;" />
            </label>
          </div>
        </details>
        <span class="sb-meta" id="sbSyncMeta"></span>
      </div>
    </div>
  </aside>

  <!-- RIGHT MAIN STAGE -->
  <main class="main-stage">
    <!-- VIEW 1: DAILY RESEARCH (DEFAULT HOME) -->
    <section class="view active" id="view-daily">
      <div class="card">
        <div class="card-title">
          <span>
            📅 近 28 天研究日历
            <small style="font-weight:500;color:var(--text-3);margin-left:6px;">
              <span style="display:inline-block;width:9px;height:9px;border-radius:3px;background:var(--sage-bg);border:1px solid var(--sage);vertical-align:middle;margin-right:2px;"></span>绿底 美东打卡 ·
              <span style="color:var(--accent);font-weight:800;">★</span> 美东正式提交 ·
              底部数字 = 北京时间当日跑数/过线
            </small>
          </span>
          <span class="card-sub num" id="liveClockInfo"></span>
        </div>
        <div class="cal-grid" id="dailyCalGrid"></div>
        <div style="margin-top:8px;font-size: calc(11.75px * var(--fs));color:var(--text-3);">
          时区规则：<strong>绿底打卡与正式提交（★）按美东时间（America/New_York）对齐</strong>，与 BRAIN 官方 Streak 一致；<strong>点击任意日期后，下方展示的是该日北京时间（UTC+8）内跑出的所有回测与复盘</strong>。
        </div>
      </div>

      <div class="day-header-bar" id="dailyHeaderBar"></div>
      <div class="grid-4" id="dailyKpis"></div>

      <div class="card section-gap" id="dailyOutlineCard"></div>

      <div class="card section-gap">
        <div class="card-title">
          <span id="dailyRunsTitle">当日回测明细</span>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
            <div class="chips" id="dailyFilterChips"></div>
            <select id="dailySortSel" style="padding:4px 8px;font-size: calc(12px * var(--fs));">
              <option value="quality">质量优先（过线/低相关在前）</option>
              <option value="time_desc">按时间倒序（最新在前）</option>
            </select>
          </div>
        </div>
        <div id="dailyRunsList"></div>
      </div>
    </section>

    <!-- VIEW 2: CANDIDATE POOL -->
    <section class="view" id="view-pool">
      <div class="card">
        <div class="card-title">
          <span>🎯 跨日可用候选池（过线 · 未提交 · 相关性能通过）</span>
          <span class="card-sub" id="poolSummarySub"></span>
        </div>
        <div class="toolbar">
          <div class="chips" id="poolDateChips">
            <button class="chip active" data-pd="all">全部日期</button>
            <button class="chip" data-pd="today" id="poolTodayChip">今天</button>
            <button class="chip" data-pd="3d">近 3 天</button>
            <button class="chip" data-pd="older">更早</button>
          </div>
          <select id="poolDsFilter"><option value="">全部数据集</option></select>
          <input type="search" id="poolSearch" placeholder="过滤 ID / 公式 / 笔记..." style="flex:1;min-width:180px;" />
        </div>
        <div style="font-size: calc(11.75px * var(--fs));color:var(--text-3);">
          提示：点击任意行在右侧滑出<strong>表达式拆解抽屉</strong>；点击行内<strong>日期徽章</strong>可直接跳到那天的「每日研究」复盘。
        </div>
      </div>
      <div id="poolGroupsWrap" class="section-gap" style="display:flex;flex-direction:column;gap:14px;"></div>
    </section>

    <!-- VIEW 3: ACTIVE PORTFOLIO -->
    <section class="view" id="view-portfolio">
      <div class="grid-5" id="overviewKpis"></div>

      <div class="grid-2 overview-main section-gap">
        <div class="card">
          <div class="card-title">
            <span>ACTIVE 主力组合表现</span>
            <span class="card-sub">点击任意行打开表达式拆解抽屉</span>
          </div>
          <div class="table-wrap" id="activeTableWrap"></div>
        </div>
        <div class="card">
          <div class="card-title">
            <span>USA delay=1 金字塔倍率 &amp; 覆盖</span>
            <span class="card-sub">优先占满 1.3x 空白大类</span>
          </div>
          <div class="table-wrap" id="pyramidTableWrap"></div>
        </div>
      </div>

      <div class="grid-2 section-gap">
        <div class="card">
          <div class="card-title">
            <span>5 年累计 PnL 净值曲线对比（2019–2023）</span>
            <span class="card-sub">勾选因子叠加对比</span>
          </div>
          <div class="chart-legend" id="pnlLegend"></div>
          <div class="chart-wrap"><svg class="chart-svg" id="pnlSvg" viewBox="0 0 640 260"></svg></div>
        </div>
        <div class="card">
          <div class="card-title">
            <span>4 年日收益相关性热力图（非累计 PnL）</span>
            <span class="card-sub">绿 &lt; 0.50 · 琥珀 0.50–0.70 · 红 ≥ 0.70</span>
          </div>
          <div class="table-wrap" id="heatmapWrap"></div>
          <div style="margin-top:9px;font-size: calc(12px * var(--fs));color:var(--text-3);" id="heatmapDetail">点击任意色块查看两两相关性详情。</div>
        </div>
      </div>
    </section>

    <!-- UTILITY 1: DATASETS & 4,367 FIELDS -->
    <section class="view" id="view-datasets">
      <div class="card">
        <div class="card-title">
          <span>🗺️ USA TOP3000 delay=1 全部 14 个数据集</span>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
            <div class="chips" id="dsStateFilterChips"></div>
            <button class="btn btn-sm" id="btnResetDs">重置筛选</button>
          </div>
        </div>
        <div class="grid-4" id="datasetGrid"></div>
      </div>
      <div class="card section-gap">
        <div class="card-title">
          <span>全量 4,367 字段检索（点击字段名看详情 / 记笔记）</span>
          <span class="card-sub" id="fieldCountInfo"></span>
        </div>
        <div class="toolbar">
          <input type="search" id="fieldSearch" placeholder="搜索字段 ID 或描述（如 unsystematic / implied_volatility / operating_income）" style="flex:1;min-width:220px;" />
          <select id="fieldDsFilter"><option value="">全部数据集</option></select>
          <select id="fieldStatusFilter">
            <option value="">全部状态</option>
            <option value="active">已上线 ACTIVE</option>
            <option value="tested">已实测</option>
            <option value="queued">队列待测</option>
            <option value="unexplored">未探索</option>
            <option value="noted">已有笔记</option>
          </select>
          <select id="fieldTypeFilter">
            <option value="">全部类型</option>
            <option value="MATRIX">MATRIX</option>
            <option value="VECTOR">VECTOR</option>
            <option value="GROUP">GROUP</option>
          </select>
          <select id="fieldSort">
            <option value="ac_desc">按热度降序</option>
            <option value="cov_desc">按覆盖率降序</option>
            <option value="tested_desc">优先已实测</option>
            <option value="id_asc">按字段名 A-Z</option>
          </select>
        </div>
        <div class="table-wrap" id="fieldTableWrap"></div>
        <div class="toolbar" style="margin-top:11px;margin-bottom:0;justify-content:space-between;">
          <span class="card-sub" id="fieldPageInfo"></span>
          <div style="display:flex;gap:8px;">
            <button class="btn btn-sm" id="btnFieldPrev">上一页</button>
            <button class="btn btn-sm" id="btnFieldNext">下一页</button>
          </div>
        </div>
      </div>
    </section>

    <!-- UTILITY 2: ERROR NOTEBOOK, TEMPLATES, PLAYBOOKS & QUEUE -->
    <section class="view" id="view-toolbox">
      <div class="subtabs" id="toolboxSubtabs">
        <button class="subtab-btn active" data-sub="errors">📕 错题复盘库</button>
        <button class="subtab-btn" data-sub="templates">🧰 高胜率模板 &amp; 诊断表</button>
        <button class="subtab-btn" data-sub="playbooks">🧭 全量数据集挖掘剧本</button>
        <button class="subtab-btn" data-sub="queue">⏳ option8/9 定时队列</button>
      </div>

      <!-- Subpane 1: Errors -->
      <div class="subpane active" id="sub-errors">
        <div class="card">
          <div class="card-title">
            <span>错题复盘库（点击任意卡片滑出拆解抽屉）</span>
            <span class="card-sub" id="errorCountInfo"></span>
          </div>
          <div class="chips" id="errorFilterChips" style="margin-bottom:12px;"></div>
          <div class="grid-2" id="errorCardsWrap"></div>
        </div>
      </div>

      <!-- Subpane 2: Templates & Diagnostics -->
      <div class="subpane" id="sub-templates">
        <div class="grid-2">
          <div class="card">
            <div class="card-title">
              <span>高胜率模板库（白话解读 + 复制代码）</span>
              <span class="card-sub">同步自 SKILL.md 4.1</span>
            </div>
            <div id="templatesWrap" style="display:flex;flex-direction:column;gap:10px;"></div>
          </div>
          <div style="display:flex;flex-direction:column;gap:14px;">
            <div class="card">
              <div class="card-title"><span>问题诊断与修复速查</span></div>
              <div class="table-wrap" id="diagnosticsWrap"></div>
            </div>
            <div class="card">
              <div class="card-title"><span>核心一句话铁律</span></div>
              <ol id="coreRulesWrap" style="margin:0;padding-left:20px;display:flex;flex-direction:column;gap:7px;font-size: calc(12.75px * var(--fs));"></ol>
            </div>
          </div>
        </div>
      </div>

      <!-- Subpane 3: Full Mining Playbooks -->
      <div class="subpane" id="sub-playbooks">
        <div class="card">
          <div class="card-title">
            <span id="miningFrameworkTitle">Alpha 挖掘通用 4 步法 &amp; 止损切换决策大纲</span>
            <button class="btn btn-sm" id="btnToggleFramework">展开/折叠总纲</button>
          </div>
          <div id="miningFrameworkBody"></div>
        </div>
        <div class="card section-gap">
          <div class="card-title">
            <span>逐数据集挖掘思维过程 &amp; 切换复盘剧本</span>
            <span class="card-sub">点击卡片即可滑出表达式拆解抽屉</span>
          </div>
          <div class="ds-pill-bar" id="miningDsPills"></div>
          <div id="miningDatasetDetail"></div>
        </div>
      </div>

      <!-- Subpane 4: Option8/9 Queue -->
      <div class="subpane" id="sub-queue">
        <div class="grid-3" id="streakKpis"></div>
        <div class="card section-gap">
          <div class="card-title">
            <span>option8 / option9 每日定时研究队列（1.3x 最高倍率）</span>
            <div class="chips" id="queueFilterChips">
              <button class="chip active" data-qf="all">全部</button>
              <button class="chip" data-qf="pending">待测</button>
              <button class="chip" data-qf="done">已跑完</button>
            </div>
          </div>
          <div class="grid-2" id="queueCardsWrap"></div>
        </div>
      </div>
    </section>
  </main>
</div>

<!-- SLIDE-OVER EXPRESSION INSPECTOR DRAWER -->
<div class="drawer-backdrop" id="alphaDrawerBackdrop"></div>
<aside class="drawer" id="alphaDrawer" aria-hidden="true">
  <div class="drawer-top" id="alphaDrawerTop"></div>
  <div class="drawer-body" id="alphaDrawerBody"></div>
</aside>

<!-- FIELD DETAIL MODAL -->
<div class="modal-backdrop" id="fieldModalBackdrop">
  <div class="modal" id="fieldModalBody"></div>
</div>
<!-- GLOSSARY MODAL -->
<div class="modal-backdrop" id="glossaryModalBackdrop">
  <div class="modal" id="glossaryModalBody" style="max-width:780px;"></div>
</div>
<!-- FLOATING INLINE GLOSSARY POPOVER -->
<div class="glossary-popover" id="glossaryPopover" role="dialog" aria-live="polite"></div>
<div class="toast" id="toast"></div>

<script id="dashboard-data" type="application/json">__PAYLOAD_JSON__</script>
<script>
(function() {
  const DATA = JSON.parse(document.getElementById("dashboard-data").textContent);
  const M = DATA.meta;
  const SUBS = DATA.submissions || [];
  const LS_KEY = "wq_brain_dashboard_notes_v1";
  const THEME_MODE_KEY = "wq_brain_dashboard_theme_mode_v2";
  const FS_KEY = "wq_dashboard_font_scale_v2";

  const FIELD_MAP = {};
  for (const f of DATA.fields) {
    FIELD_MAP[f[0]] = { id: f[0], ds: f[1], cat: f[2], type: f[3], cov: f[4], ac: f[5], desc: f[6], desc_zh: f[7] || "" };
  }
  const ALPHA_MAP = {};
  const ALPHAS_BY_BJT = {};
  for (const a of DATA.alphas) {
    ALPHA_MAP[a.id] = a;
    if (a.bjt_date) {
      (ALPHAS_BY_BJT[a.bjt_date] = ALPHAS_BY_BJT[a.bjt_date] || []).push(a);
    }
  }
  // Same rule as check_submission.py: below 0.7, or Sharpe at least 10% above every alpha it resembles.
  const corrOk = a => a.corr_state === "clean" || a.corr_state === "exempt";
  const HISTORY_BY_BJT = {};
  for (const h of (DATA.skill && DATA.skill.history) || []) {
    if (h.bjt_date) {
      (HISTORY_BY_BJT[h.bjt_date] = HISTORY_BY_BJT[h.bjt_date] || []).push(h);
    }
  }
  const MINING_PB = DATA.mining_playbooks || { framework: null, datasets: [] };
  const MINING_DS_MAP = {};
  for (const pb of (MINING_PB.datasets || [])) MINING_DS_MAP[pb.id] = pb;

  // LocalStorage Notes
  function loadLocalNotes() {
    try {
      const raw = localStorage.getItem(LS_KEY);
      if (raw) {
        const p = JSON.parse(raw);
        return { alphas: p.alphas || {}, fields: p.fields || {} };
      }
    } catch (e) {}
    return { alphas: {}, fields: {} };
  }
  function saveLocalNotes(notes) {
    try { localStorage.setItem(LS_KEY, JSON.stringify(notes)); } catch (e) {}
  }
  let LOCAL_NOTES = loadLocalNotes();

  function getAlphaNote(aid) {
    const seed = (DATA.seed_notes.alphas && DATA.seed_notes.alphas[aid]) || {};
    const loc = (LOCAL_NOTES.alphas && LOCAL_NOTES.alphas[aid]) || {};
    return {
      title: loc.title || seed.title || "",
      economics: loc.economics || seed.economics || "",
      takeaway: loc.takeaway || seed.takeaway || "",
      user_note: loc.user_note || seed.user_note || "",
      tags: Array.from(new Set([...(seed.tags || []), ...(loc.tags || [])])),
    };
  }
  function getFieldNote(fid) {
    if (LOCAL_NOTES.fields && LOCAL_NOTES.fields[fid]) return LOCAL_NOTES.fields[fid];
    if (DATA.field_status[fid] && DATA.field_status[fid].note) return DATA.field_status[fid].note;
    return "";
  }

  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), 2200);
  }
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function fmtNum(v, d = 2, suffix = "") {
    if (v === null || v === undefined || Number.isNaN(v)) return "—";
    return Number(v).toFixed(d) + suffix;
  }
  function fmtPct(v, d = 1) {
    if (v === null || v === undefined || Number.isNaN(v)) return "—";
    return (Number(v) * 100).toFixed(d) + "%";
  }
  function dayDiff(a, b) {
    return Math.round((Date.parse(a + "T00:00:00Z") - Date.parse(b + "T00:00:00Z")) / 86400000);
  }
  function shiftIsoDate(iso, deltaDays) {
    const parts = iso.split("-").map(Number);
    const d = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]) + deltaDays * 86400000);
    return d.toISOString().slice(0, 10);
  }
  function etDateOf(dt) {
    return new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(dt);
  }
  function renderDateBadge(bjtDate) {
    if (!bjtDate) return `<span class="pill">—</span>`;
    const isToday = bjtDate === M.today_bjt;
    const label = isToday ? `今天 ${bjtDate.slice(5)}` : bjtDate.slice(5);
    return `<button type="button" class="date-badge ${isToday ? "is-today" : ""}" data-jump-date="${esc(bjtDate)}" title="点击跳到北京时间 ${esc(bjtDate)} 的每日研究">${esc(label)}</button>`;
  }

  // ===== GLOSSARY ENGINE =====
  const GLOSSARY_LIST = DATA.glossary || [];
  const GLOSSARY_MAP = {};
  const GLOSSARY_MATCHERS = [];
  for (const g of GLOSSARY_LIST) {
    GLOSSARY_MAP[g.id] = g;
    const keys = new Set([g.term, ...(g.aliases || [])]);
    for (const k of keys) {
      if (!k || String(k).length < 2) continue;
      const alias = String(k);
      const exactCase = /^[A-Z0-9_]{2,6}$/.test(alias) || alias === "Fit";
      GLOSSARY_MATCHERS.push({
        alias, aliasLower: alias.toLowerCase(), id: g.id, exactCase,
        needLeftBound: /^[A-Za-z0-9_]/.test(alias[0]),
        needRightBound: /[A-Za-z0-9_]$/.test(alias[alias.length - 1]),
      });
    }
  }
  GLOSSARY_MATCHERS.sort((a, b) => b.alias.length - a.alias.length);
  const isAsciiWordChar = ch => (ch ? /[A-Za-z0-9_]/.test(ch) : false);

  function annotateGlossary(rawText, seenIds = null) {
    const text = String(rawText == null ? "" : rawText);
    if (!text || !GLOSSARY_MATCHERS.length) return esc(text);
    const seen = seenIds || new Set();
    const lower = text.toLowerCase();
    let out = "", i = 0;
    while (i < text.length) {
      let matched = null;
      for (const m of GLOSSARY_MATCHERS) {
        if (seen.has(m.id) || i + m.alias.length > text.length) continue;
        const ok = m.exactCase ? text.startsWith(m.alias, i) : lower.startsWith(m.aliasLower, i);
        if (!ok) continue;
        if (m.needLeftBound && i > 0 && isAsciiWordChar(text[i - 1])) continue;
        if (m.needRightBound && i + m.alias.length < text.length && isAsciiWordChar(text[i + m.alias.length])) continue;
        matched = m; break;
      }
      if (matched) {
        seen.add(matched.id);
        out += `<button type="button" class="g-term" data-term-id="${esc(matched.id)}">${esc(text.slice(i, i + matched.alias.length))}</button>`;
        i += matched.alias.length;
      } else {
        out += esc(text[i]); i += 1;
      }
    }
    return out;
  }
  function annotateMarkdownText(rawText, seenIds = null) {
    const text = String(rawText == null ? "" : rawText);
    const seen = seenIds || new Set();
    return text.split(/(`[^`]+`)/g).map(cp => {
      if (cp.startsWith("`") && cp.endsWith("`") && cp.length >= 2) {
        return `<code class="mono" style="background:var(--bg-code);padding:1px 4px;border-radius:4px;">${esc(cp.slice(1, -1))}</code>`;
      }
      return cp.split(/(\*\*[^*]+\*\*)/g).map(bp => {
        if (bp.startsWith("**") && bp.endsWith("**") && bp.length >= 4) {
          return `<strong>${annotateGlossary(bp.slice(2, -2), seen)}</strong>`;
        }
        return annotateGlossary(bp, seen);
      }).join("");
    }).join("");
  }

  // Glossary Popover & Modal
  const gpEl = document.getElementById("glossaryPopover");
  let gpAnchor = null, gpPinned = false, gpHideTimer = null;
  function hideGlossaryPopover() {
    clearTimeout(gpHideTimer);
    if (gpAnchor) gpAnchor.classList.remove("active");
    gpAnchor = null; gpPinned = false; gpEl.classList.remove("open");
  }
  function showGlossaryPopover(termId, anchor, pin = false) {
    const g = GLOSSARY_MAP[termId];
    if (!g) return;
    clearTimeout(gpHideTimer);
    if (gpAnchor && gpAnchor !== anchor) gpAnchor.classList.remove("active");
    gpAnchor = anchor; gpAnchor.classList.add("active"); gpPinned = pin;
    gpEl.innerHTML = `
      <div class="gp-head">
        <div>
          <span class="pill pill-slate" style="font-size: calc(10.5px * var(--fs));margin-bottom:2px;">${esc(g.category)}</span>
          <div class="gp-title">${esc(g.term)}</div>
        </div>
        <button class="btn btn-sm" id="gpCloseBtn">✕</button>
      </div>
      <div class="gp-short">${esc(g.short)}</div>
      ${g.detail ? `<div class="gp-detail">${esc(g.detail)}</div>` : ""}
      ${g.example ? `<div class="gp-example"><strong>打个比方：</strong>${esc(g.example)}</div>` : ""}
    `;
    const rect = anchor.getBoundingClientRect();
    const popW = Math.min(360, window.innerWidth - 24);
    gpEl.style.maxWidth = popW + "px";
    gpEl.classList.add("open");
    const ph = gpEl.offsetHeight || 160;
    let left = Math.max(12, Math.min(rect.left, window.innerWidth - popW - 12));
    let top = rect.bottom + 8;
    if (top + ph > window.innerHeight - 12 && rect.top - ph - 8 > 12) top = rect.top - ph - 8;
    gpEl.style.left = left + "px"; gpEl.style.top = Math.max(12, top) + "px";
    document.getElementById("gpCloseBtn").onclick = hideGlossaryPopover;
  }
  document.addEventListener("mouseover", e => {
    const t = e.target.closest(".g-term");
    if (t && !gpPinned) showGlossaryPopover(t.dataset.termId, t, false);
    else if (gpEl.contains(e.target)) clearTimeout(gpHideTimer);
  });
  document.addEventListener("mouseout", e => {
    if ((e.target.closest(".g-term") || gpEl.contains(e.target)) && !gpPinned) {
      const to = e.relatedTarget;
      if (to && (to.closest?.(".g-term") || gpEl.contains(to))) return;
      gpHideTimer = setTimeout(hideGlossaryPopover, 160);
    }
  });
  let glossaryCatFilter = "ALL";
  function openGlossaryModal(initialQuery = "") {
    hideGlossaryPopover();
    const cats = ["ALL", ...Array.from(new Set(GLOSSARY_LIST.map(g => g.category).filter(Boolean)))];
    document.getElementById("glossaryModalBody").innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:10px;">
        <div>
          <div style="font-size: calc(16px * var(--fs));font-weight:800;">📖 量化与金融术语大白话词典（${GLOSSARY_LIST.length} 条）</div>
          <div class="card-sub">正文带虚线处悬停/点击可即查，也可在此搜索</div>
        </div>
        <button class="btn btn-sm" id="btnCloseGlossaryModal">关闭</button>
      </div>
      <div class="toolbar"><input type="search" id="glossarySearchInp" value="${esc(initialQuery)}" placeholder="搜索术语（如 EV / 零中心化 / 应计 / 期权）..." style="flex:1;" /></div>
      <div class="chips" id="glossaryCatChips" style="margin-bottom:10px;"></div>
      <div id="glossaryListWrap" style="display:flex;flex-direction:column;gap:8px;"></div>
    `;
    document.getElementById("glossaryModalBackdrop").classList.add("open");
    document.getElementById("btnCloseGlossaryModal").onclick = () => document.getElementById("glossaryModalBackdrop").classList.remove("open");
    function renderG() {
      const q = (document.getElementById("glossarySearchInp").value || "").trim().toLowerCase();
      document.getElementById("glossaryCatChips").innerHTML = cats.map(c =>
        `<button class="chip ${glossaryCatFilter===c?"active":""}" data-gcat="${esc(c)}">${c === "ALL" ? "全部" : esc(c)}</button>`
      ).join("");
      document.getElementById("glossaryCatChips").querySelectorAll("[data-gcat]").forEach(b => {
        b.onclick = () => { glossaryCatFilter = b.dataset.gcat; renderG(); };
      });
      const list = GLOSSARY_LIST.filter(g => {
        if (glossaryCatFilter !== "ALL" && g.category !== glossaryCatFilter) return false;
        if (!q) return true;
        return `${g.term} ${(g.aliases||[]).join(" ")} ${g.short} ${g.detail||""} ${g.example||""}`.toLowerCase().includes(q);
      });
      document.getElementById("glossaryListWrap").innerHTML = list.length ? list.map(g => `
        <div class="glossary-item">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <strong>${esc(g.term)}</strong><span class="pill pill-slate">${esc(g.category)}</span>
          </div>
          <div style="font-weight:600;">${esc(g.short)}</div>
          ${g.detail ? `<div style="font-size: calc(12px * var(--fs));color:var(--text-2);">${esc(g.detail)}</div>` : ""}
          ${g.example ? `<div class="gp-example"><strong>打个比方：</strong>${esc(g.example)}</div>` : ""}
        </div>
      `).join("") : `<div class="card-sub">无匹配术语</div>`;
    }
    renderG();
    document.getElementById("glossarySearchInp").addEventListener("input", renderG);
  }
  document.getElementById("btnGlossary").addEventListener("click", () => openGlossaryModal(""));
  document.getElementById("glossaryModalBackdrop").addEventListener("click", e => {
    if (e.target.id === "glossaryModalBackdrop") e.target.classList.remove("open");
  });

  // ===== THEME & FONT SCALE =====
  const DARK_START_HOUR = 18;
  const LIGHT_START_HOUR = 7;
  function getAutoTheme(now = new Date()) {
    const h = now.getHours();
    return (h >= DARK_START_HOUR || h < LIGHT_START_HOUR) ? "night" : "cream";
  }
  let themeMode = (() => {
    try {
      const saved = localStorage.getItem(THEME_MODE_KEY);
      return (saved === "night" || saved === "cream" || saved === "auto") ? saved : "auto";
    } catch (e) {
      return "auto";
    }
  })();
  function applyThemeMode(mode, persist = true) {
    themeMode = (mode === "night" || mode === "cream") ? mode : "auto";
    const resolved = themeMode === "auto" ? getAutoTheme() : themeMode;
    document.documentElement.setAttribute("data-theme", resolved);
    const btnDesktop = document.getElementById("btnThemeToggle");
    const btnMobile = document.getElementById("btnMobileTheme");
    const lbl = themeMode === "auto"
      ? (resolved === "night" ? "◐ 自动·夜" : "◐ 自动·日")
      : (themeMode === "night" ? "☾ 夜间" : "☀ 日间");
    const tip = themeMode === "auto"
      ? `自动切换（当前：${resolved === "night" ? "夜间" : "日间"}；07:00 日间 / 18:00 夜间，点击切换手动模式）`
      : (themeMode === "night" ? "手动夜间模式（点击切换为手动日间）" : "手动日间模式（点击恢复自动切换）");
    btnDesktop.textContent = lbl;
    btnMobile.textContent = lbl;
    btnDesktop.title = tip;
    btnMobile.title = tip;
    if (persist) {
      try { localStorage.setItem(THEME_MODE_KEY, themeMode); } catch (e) {}
    }
  }
  function syncAutoTheme() {
    if (themeMode === "auto") applyThemeMode("auto", false);
  }
  applyThemeMode(themeMode, false);
  const cycleThemeMode = () => {
    const next = themeMode === "auto" ? "night" : (themeMode === "night" ? "cream" : "auto");
    applyThemeMode(next, true);
  };
  document.getElementById("btnThemeToggle").addEventListener("click", cycleThemeMode);
  document.getElementById("btnMobileTheme").addEventListener("click", cycleThemeMode);
  setInterval(syncAutoTheme, 30000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) syncAutoTheme(); });
  window.addEventListener("focus", syncAutoTheme);

  const FS_STEPS = [0.95, 1.05, 1.15, 1.25, 1.4];
  function applyFs(v) {
    document.documentElement.style.setProperty("--fs", v);
    document.getElementById("fsLabel").textContent = Math.round(v * 100) + "%";
    try { localStorage.setItem(FS_KEY, String(v)); } catch (e) {}
  }
  let fsIdx = (() => {
    let v = NaN; try { v = parseFloat(localStorage.getItem(FS_KEY)); } catch (e) {}
    const i = FS_STEPS.indexOf(v); return i >= 0 ? i : 1;
  })();
  applyFs(FS_STEPS[fsIdx]);
  document.getElementById("btnFsDown").addEventListener("click", () => { fsIdx = Math.max(0, fsIdx - 1); applyFs(FS_STEPS[fsIdx]); });
  document.getElementById("btnFsUp").addEventListener("click", () => { fsIdx = Math.min(FS_STEPS.length - 1, fsIdx + 1); applyFs(FS_STEPS[fsIdx]); });

  // Mobile sidebar
  function closeMobileSidebar() {
    document.getElementById("sidebar").classList.remove("mobile-open");
    document.getElementById("sbBackdrop").classList.remove("open");
  }
  document.getElementById("btnMobileMenu").addEventListener("click", () => {
    document.getElementById("sidebar").classList.toggle("mobile-open");
    document.getElementById("sbBackdrop").classList.toggle("open");
  });
  document.getElementById("sbBackdrop").addEventListener("click", closeMobileSidebar);

  // Notes Export/Import
  document.addEventListener("click", e => {
    const m = document.getElementById("notesMenu");
    if (m.open && (!m.contains(e.target) || e.target.closest(".menu-item"))) {
      if (e.target.closest("label.menu-item")) setTimeout(() => { m.open = false; }, 0);
      else m.open = false;
    }
  });
  document.getElementById("btnExportNotes").addEventListener("click", () => {
    const mergedAlphas = {};
    for (const a of DATA.alphas) {
      const n = getAlphaNote(a.id);
      if (n.title || n.economics || n.takeaway || n.user_note || n.tags.length) mergedAlphas[a.id] = n;
    }
    const mergedFields = Object.assign({}, DATA.seed_notes.fields || {}, LOCAL_NOTES.fields || {});
    const blob = new Blob([JSON.stringify({
      version: 1, exported_at: new Date().toISOString(),
      alphas: mergedAlphas, fields: mergedFields, streak_extra_dates: DATA.streak_dates,
    }, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = "alpha_notes_export.json"; a.click();
    showToast("已导出笔记 JSON");
  });
  document.getElementById("inputImportNotes").addEventListener("change", e => {
    const file = e.target.files[0]; if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const inc = JSON.parse(reader.result);
        LOCAL_NOTES.alphas = Object.assign({}, LOCAL_NOTES.alphas, inc.alphas || {});
        LOCAL_NOTES.fields = Object.assign({}, LOCAL_NOTES.fields, inc.fields || {});
        saveLocalNotes(LOCAL_NOTES);
        renderDailyView(); renderPoolView(); renderFieldTable(); renderErrors();
        if (currentDrawerAlphaId) openAlphaDrawer(currentDrawerAlphaId);
        showToast("笔记 JSON 已导入！");
      } catch (err) { showToast("导入失败：JSON 格式无效"); }
    };
    reader.readAsText(file); e.target.value = "";
  });

  // ===== SIDEBAR METADATA & EST STATUS =====
  function renderEstStatus() {
    const box = document.getElementById("estStatusBox");
    const nowEt = etDateOf(new Date());
    const todaySubs = SUBS.filter(x => x.et_date === nowEt);
    const last = SUBS[0];
    const subLink = x => `<a href="${esc("https://platform.worldquantbrain.com/alpha/" + x.id)}" target="_blank" rel="noopener" class="mono">${esc(x.id)}</a>`;
    if (todaySubs.length) {
      box.className = "est-status-box yes";
      box.innerHTML = `<strong>美东 ${nowEt.slice(5)} 已提交 ✅</strong> · 连续 <strong>${M.streak_days}天</strong><div style="margin-top:2px;">${todaySubs.map(subLink).join(" ")}</div>`;
    } else {
      box.className = "est-status-box";
      const lastTxt = last ? `上次 ${subLink(last)} (${dayDiff(nowEt, last.et_date)}天前)` : "暂无提交";
      box.innerHTML = `<strong>美东 ${nowEt.slice(5)}</strong> · Streak <strong>${M.streak_days}天</strong> ${M.today_et_done ? "✅" : "⏳"}<div style="margin-top:2px;">今日未提交 · ${lastTxt}</div>`;
    }
  }
  renderEstStatus();
  setInterval(renderEstStatus, 60000);
  document.getElementById("sbSyncMeta").textContent = `更新 ${M.generated_at_bjt.slice(5, 16)}`;

  const todayRunsCount = (ALPHAS_BY_BJT[M.today_bjt] || []).length;
  const ERROR_ALPHAS = DATA.alphas.filter(a => !a.is_passing || (a.status !== "ACTIVE" && a.error_tags.length > 0));
  document.getElementById("badgeDaily").textContent = todayRunsCount ? `今${todayRunsCount}跑` : "0";
  document.getElementById("badgePool").textContent = M.usable_pool_count;
  document.getElementById("badgeActive").textContent = M.active_count;
  document.getElementById("badgeFields").textContent = M.total_fields;
  document.getElementById("badgeToolbox").textContent = ERROR_ALPHAS.length;

  // ===== SIDEBAR NAVIGATION =====
  let currentView = "daily";
  function switchView(viewId) {
    currentView = viewId;
    document.querySelectorAll("#sidebarNav .nav-btn").forEach(b => b.classList.toggle("active", b.dataset.view === viewId));
    document.querySelectorAll(".main-stage > .view").forEach(v => v.classList.toggle("active", v.id === "view-" + viewId));
    closeMobileSidebar();
    window.scrollTo(0, 0);
  }
  document.getElementById("sidebarNav").addEventListener("click", e => {
    const btn = e.target.closest(".nav-btn");
    if (!btn) return;
    switchView(btn.dataset.view);
  });

  // ===== SIDEBAR GLOBAL SEARCH =====
  const gsInp = document.getElementById("globalSearchInp");
  const gsPop = document.getElementById("globalSearchPop");
  function renderGlobalSearch() {
    const q = gsInp.value.trim().toLowerCase();
    if (!q) { gsPop.classList.remove("open"); gsPop.innerHTML = ""; return; }
    const aMatches = DATA.alphas.filter(a => {
      const n = getAlphaNote(a.id);
      return `${a.id} ${a.expression} ${a.dataset} ${a.bjt_date} ${n.title} ${n.user_note} ${a.core_formula_zh}`.toLowerCase().includes(q);
    }).slice(0, 7);
    const fMatches = DATA.fields.filter(f => {
      return f[0].toLowerCase().includes(q) || f[1].toLowerCase().includes(q) || f[6].toLowerCase().includes(q);
    }).slice(0, 6);

    let html = "";
    if (aMatches.length) {
      html += `<div class="sb-sr-group">Alpha（点击打开拆解抽屉）</div>`;
      html += aMatches.map(a => {
        const n = getAlphaNote(a.id);
        return `<div class="sb-sr-item" data-gs-alpha="${esc(a.id)}">
          <div style="min-width:0;flex:1;">
            <div><strong class="mono">${esc(a.id)}</strong> <span class="pill pill-plum">${esc(a.dataset)}</span> <span class="card-sub">${esc(a.bjt_date.slice(5))}</span></div>
            <div class="sb-sr-sub">${esc(n.title || a.core_formula_zh || a.expression)}</div>
          </div>
          <span class="num" style="font-weight:700;color:${a.is_passing?"var(--sage)":"var(--text-3)"};">Sh ${fmtNum(a.sharpe)}</span>
        </div>`;
      }).join("");
    }
    if (fMatches.length) {
      html += `<div class="sb-sr-group">字段（点击看详情/记笔记）</div>`;
      html += fMatches.map(f => `<div class="sb-sr-item" data-gs-field="${esc(f[0])}">
        <div style="min-width:0;flex:1;">
          <div><strong class="mono" style="color:var(--plum);">${esc(f[0])}</strong> <span class="pill">${esc(f[1])}</span></div>
          <div class="sb-sr-sub">${esc(f[6] || "—")}</div>
        </div>
        <span class="num card-sub">${Math.round(f[4]*100)}%</span>
      </div>`).join("");
    }
    if (!html) html = `<div style="padding:10px;color:var(--text-3);font-size: calc(12px * var(--fs));">未找到匹配的 Alpha 或字段</div>`;
    gsPop.innerHTML = html;
    gsPop.classList.add("open");
  }
  gsInp.addEventListener("input", renderGlobalSearch);
  gsInp.addEventListener("focus", renderGlobalSearch);
  gsPop.addEventListener("click", e => {
    const aEl = e.target.closest("[data-gs-alpha]");
    if (aEl) { gsPop.classList.remove("open"); closeMobileSidebar(); openAlphaDrawer(aEl.dataset.gsAlpha); return; }
    const fEl = e.target.closest("[data-gs-field]");
    if (fEl) { gsPop.classList.remove("open"); closeMobileSidebar(); openFieldModal(fEl.dataset.gsField); return; }
  });
  document.addEventListener("click", e => {
    if (!e.target.closest(".sb-search-wrap")) gsPop.classList.remove("open");
  });

  // ===== FASTEXPR HIGHLIGHTER =====
  function highlightFastExpr(expr) {
    const re = /(\s+|\d+(?:\.\d+)?|[A-Za-z_][A-Za-z0-9_]*|==|!=|<=|>=|[+\-*/=<>(),;]|.)/g;
    const parts = String(expr || "").match(re) || [];
    const isSpace = p => /^\s+$/.test(p);
    const nextNonSpace = i => { for (let j = i + 1; j < parts.length; j++) if (!isSpace(parts[j])) return parts[j]; return ""; };
    const nonSpace = parts.filter(p => !isSpace(p));
    const localVars = new Set();
    for (let i = 0; i < nonSpace.length - 1; i++) {
      if (/^[A-Za-z_]/.test(nonSpace[i]) && nonSpace[i+1] === "=" && (i === 0 || nonSpace[i-1] === ";")) localVars.add(nonSpace[i]);
    }
    const errs = new Set(), open = [];
    parts.forEach((p, i) => {
      if (p === "(") open.push(i);
      else if (p === ")") { if (open.length) open.pop(); else errs.add(i); }
    });
    open.forEach(i => errs.add(i));

    const stack = [];
    const pathOf = extra => stack.map(c => c.op || "( )").concat(extra ? [extra] : []).join(" › ");
    const argCtx = () => {
      if (!stack.length) return "";
      const top = stack[stack.length - 1];
      let arg = "";
      if (top.op) {
        const sig = ((DATA.operators[top.op.toLowerCase()] || {}).args || "").split("|").filter(Boolean);
        const name = top.kw ? (sig.find(x => x.split("（")[0] === top.kw) || top.kw) : (sig[top.argIdx] || "");
        arg = `${top.op} 的第 ${top.argIdx + 1} 个参数` + (name ? `：${name}` : "");
      }
      return ` data-path="${esc(pathOf())}" data-arg="${esc(arg)}"`;
    };
    const selfCtx = op => ` data-path="${esc(pathOf(op))}"`;

    let out = "", pendingOp = null;
    for (let i = 0; i < parts.length; i++) {
      const p = parts[i];
      if (isSpace(p)) { out += p; continue; }
      if (p === "(") {
        const err = errs.has(i);
        if (!err && !pendingOp) out += `<span class="call">`;
        out += `<span class="paren${err ? " err" : ""}" data-d="${stack.length % 3}"${selfCtx(pendingOp || "( )")}>(</span>`;
        if (err) { if (pendingOp) out += `</span>`; }
        else stack.push({ op: pendingOp, argIdx: 0, kw: null });
        pendingOp = null; continue;
      }
      if (p === ")") {
        if (errs.has(i)) { out += `<span class="paren err">)</span>`; continue; }
        const c = stack.pop();
        out += `<span class="paren" data-d="${stack.length % 3}"${selfCtx(c.op || "( )")}>)</span></span>`;
        continue;
      }
      if (p === "," && stack.length) {
        const top = stack[stack.length - 1]; top.argIdx++; top.kw = null;
        out += `<span${argCtx()}>,</span>`; continue;
      }
      if (/^\d/.test(p)) { out += `<span class="tok-num"${argCtx()}>${esc(p)}</span>`; continue; }
      if (/^[A-Za-z_]/.test(p)) {
        const next = nextNonSpace(i), low = p.toLowerCase();
        if (next === "(") {
          out += `<span class="call"><span class="tok-op" data-tok-type="op" data-tok-val="${esc(low)}"${selfCtx(p)}>${esc(p)}</span>`;
          pendingOp = p;
        } else if (next === "=" && stack.length) {
          stack[stack.length - 1].kw = p;
          out += `<span class="tok-kw"${argCtx()}>${esc(p)}</span>`;
        } else if (FIELD_MAP[p]) {
          out += `<span class="tok-field" data-tok-type="field" data-tok-val="${esc(p)}"${argCtx()}>${esc(p)}</span>`;
        } else if (DATA.groups[low]) {
          out += `<span class="tok-group" data-tok-type="group" data-tok-val="${esc(low)}"${argCtx()}>${esc(p)}</span>`;
        } else if (localVars.has(p)) {
          out += `<span class="tok-var"${argCtx()}>${esc(p)}</span>`;
        } else {
          out += `<span${argCtx()}>${esc(p)}</span>`;
        }
        continue;
      }
      out += stack.length ? `<span${argCtx()}>${esc(p)}</span>` : esc(p);
    }
    return out + "</span>".repeat(stack.length);
  }
  function exprBlock(expr, { id = "" } = {}) {
    const html = highlightFastExpr(expr);
    const nErr = (html.match(/class="paren err"/g) || []).length;
    const idle = nErr ? `<span class="ec-err">⚠ 有 ${nErr} 个括号没有配对</span>` : "";
    return `<div class="code-box mono expr-hl"${id ? ` id="${id}"` : ""}>${html}</div>` +
      `<div class="expr-crumb mono" data-idle="${esc(idle)}">${idle}</div>`;
  }
  document.addEventListener("mouseover", e => {
    const box = e.target.closest?.(".expr-hl"); if (!box) return;
    box.querySelectorAll(".call.hot").forEach(n => n.classList.remove("hot"));
    const call = e.target.closest(".call");
    if (call && box.contains(call)) call.classList.add("hot");
    const crumb = box.nextElementSibling;
    if (!crumb || !crumb.classList.contains("expr-crumb")) return;
    const t = e.target.closest("[data-path]");
    if (!t || !box.contains(t)) { crumb.innerHTML = crumb.dataset.idle || ""; return; }
    crumb.innerHTML = `<span class="ec-path">${esc(t.dataset.path)}</span>` +
      (t.dataset.arg ? `　→　<span class="ec-hit">${esc(t.textContent)}</span> 是 ${esc(t.dataset.arg)}` : "");
  });
  document.addEventListener("mouseout", e => {
    const box = e.target.closest?.(".expr-hl");
    if (box && !box.contains(e.relatedTarget)) {
      box.querySelectorAll(".call.hot").forEach(n => n.classList.remove("hot"));
      const crumb = box.nextElementSibling;
      if (crumb && crumb.classList.contains("expr-crumb")) crumb.innerHTML = crumb.dataset.idle || "";
    }
  });

  // ===== SHARED HELPERS FOR CARDS =====
  const ERR_LABELS = {
    ALL: "全部错题",
    SUB_UNIV_FAIL: "大盘子池未过",
    LOW_SHARPE: "Sharpe < 1.25",
    NEG_SHARPE: "Sharpe 为负（方向反）",
    LOW_FITNESS: "Fitness < 1.0",
    HIGH_TURNOVER: "换手过高 (>45%)",
    LOW_TURNOVER: "换手冻死 (<1%)",
    HIGH_DRAWDOWN: "回撤过大 (>25%)",
    HIGH_CORR: "撞车高相关 (≥0.65)",
    OOS_DECAY: "样本外衰减",
  };
  function renderRawFormulaToggle(expr) {
    if (!expr) return "";
    return `<details class="rac-raw-toggle"><summary>查看原公式</summary><div class="rac-expr mono">${esc(expr).replace(/([(,])/g, "$1<wbr>")}</div></details>`;
  }
  function renderStuckBox(text, tone) {
    if (!text) return "";
    const t = tone || "warn";
    const ico = t === "pass" ? "✅" : (t === "fail" ? "🔴" : "🟡");
    return `<div class="rac-stuck ${esc(t)}"><span>${ico}</span><span>${esc(text)}</span></div>`;
  }
  function metricTone(kind, v) {
    if (v == null || Number.isNaN(Number(v))) return "";
    const x = Number(v);
    if (kind === "sharpe") return x >= 1.6 ? "mt-great" : x >= 1.25 ? "mt-good" : x >= 0 ? "mt-warn" : "mt-bad";
    if (kind === "fitness") return x >= 1.0 ? "mt-good" : x >= 0.5 ? "mt-warn" : "mt-bad";
    if (kind === "turnover") return (x < 0.01 || x > 0.70) ? "mt-bad" : x > 0.30 ? "mt-warn" : "mt-good";
    return "";
  }
  function renderAlphaRow(a, { showDate = false } = {}) {
    const n = getAlphaNote(a.id);
    const isUsable = a.status !== "ACTIVE" && a.is_passing && corrOk(a);
    const tierCls = a.status === "ACTIVE" ? "tier-pass" : (isUsable ? (a.grade === "GOOD" || a.grade === "EXCELLENT" ? "tier-good" : "tier-pass") : "tier-fail");
    const stPill = a.status === "ACTIVE"
      ? `<span class="pill pill-sage">ACTIVE</span>`
      : isUsable
      ? `<span class="pill ${a.grade==="GOOD"||a.grade==="EXCELLENT"?"pill-amber":"pill-sage"}">${a.grade && a.grade!=="—" ? esc(a.grade) : "PASS"}</span>`
      : (a.is_passing ? `<span class="pill pill-rust">过线·交不了</span>` : `<span class="pill pill-rust">未过线</span>`);
    const corrColor = a.max_corr == null ? "var(--text-3)" : (Math.abs(a.max_corr) >= 0.70 ? "var(--rust)" : (Math.abs(a.max_corr) >= 0.60 ? "var(--amber)" : "var(--sage)"));
    return `
      <div class="alpha-row ${tierCls}" data-open-alpha="${esc(a.id)}">
        <div style="min-width:0;">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <strong class="mono">${esc(a.id)}</strong>
            ${stPill}
            <span class="pill pill-plum">${esc(a.dataset)}</span>
            <span class="card-sub">${esc(a.settings.universe)} · ${esc(a.settings.neutralization)}</span>
            ${showDate ? renderDateBadge(a.bjt_date) : (a.bjt_time ? `<span class="card-sub num">北京 ${esc(a.bjt_time)}</span>` : "")}
          </div>
          <div style="font-size: calc(12.5px * var(--fs));font-weight:650;margin-top:4px;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
            ${esc(n.title || a.core_formula_zh || a.expression)}
          </div>
          <div style="font-size: calc(11.75px * var(--fs));color:var(--text-3);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
            ${esc(n.takeaway || (a.stuck_auto && a.stuck_auto.text) || "")}
          </div>
        </div>
        <div class="ar-metrics num">
          <div class="ar-m"><span class="k">Sharpe</span><span class="v ${metricTone("sharpe", a.sharpe)}">${fmtNum(a.sharpe)}</span></div>
          <div class="ar-m"><span class="k">Fitness</span><span class="v ${metricTone("fitness", a.fitness)}">${fmtNum(a.fitness)}</span></div>
          <div class="ar-m"><span class="k">TO</span><span class="v ${metricTone("turnover", a.turnover)}">${fmtPct(a.turnover, 1)}</span></div>
          <div class="ar-m"><span class="k">Margin</span><span class="v">${a.margin_bps != null ? a.margin_bps + "bp" : "—"}</span></div>
          <div class="ar-m"><span class="k">4Y相关</span><span class="v" style="color:${corrColor};">${a.max_corr != null ? fmtNum(a.max_corr, 2) : "—"}</span></div>
        </div>
      </div>
    `;
  }

  // =========================================================================
  // VIEW 1: DAILY RESEARCH (DEFAULT HOME)
  // =========================================================================
  let selectedBjtDate = M.today_bjt;
  let dailyFilter = "all";
  let dailyErrTagFilter = "";

  function updateLiveClock() {
    const now = new Date();
    const bjt = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", dateStyle: "short", timeStyle: "medium", hour12: false }).format(now);
    const et = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", dateStyle: "short", timeStyle: "medium", hour12: false }).format(now);
    const el = document.getElementById("liveClockInfo");
    if (el) el.textContent = `北京 ${bjt} · 美东 ${et}`;
  }
  updateLiveClock();
  setInterval(updateLiveClock, 1000);

  function jumpToDailyDate(isoDate) {
    selectedBjtDate = isoDate;
    dailyFilter = "all";
    dailyErrTagFilter = "";
    switchView("daily");
    renderDailyView();
  }

  function renderDailyCalendar() {
    const doneSet = new Set(DATA.streak_dates);
    const subsByEt = {};
    for (const x of SUBS) (subsByEt[x.et_date] = subsByEt[x.et_date] || []).push(x);

    // 28 days ending at max(today_bjt, today_et) so BJT today is always visible
    const endIso = M.today_bjt >= M.today_et ? M.today_bjt : M.today_et;
    let html = "";
    for (let offset = -27; offset <= 0; offset++) {
      const iso = shiftIsoDate(endIso, offset);
      const mmdd = iso.slice(5);
      const isDoneEt = doneSet.has(iso);
      const daySubsEt = subsByEt[iso] || [];
      const bjtAlphas = ALPHAS_BY_BJT[iso] || [];
      const bjtRuns = bjtAlphas.length;
      const bjtPass = bjtAlphas.filter(a => a.is_passing).length;
      const isTodayBjt = iso === M.today_bjt;
      const isSelected = iso === selectedBjtDate;

      let runsHtml = `<span class="cal-runs empty">·</span>`;
      if (bjtPass > 0) runsHtml = `<span class="cal-runs has-pass num">${bjtRuns}跑·${bjtPass}过</span>`;
      else if (bjtRuns > 0) runsHtml = `<span class="cal-runs has-run num">${bjtRuns}跑</span>`;

      const tipLines = [
        `北京时间 ${iso}：共跑 ${bjtRuns} 条，IS 过线 ${bjtPass} 条`,
        `美东 ${iso} Streak 打卡：${isDoneEt ? "已完成 ✓" : "无记录"}`,
      ];
      if (daySubsEt.length) {
        tipLines.push(`美东正式提交 ${daySubsEt.length} 条：` + daySubsEt.map(x => `${x.id}(Sh ${fmtNum(x.sharpe)})`).join("、"));
      }
      html += `
        <div class="cal-day ${isDoneEt ? "done" : ""} ${isTodayBjt ? "is-today-bjt" : ""} ${isSelected ? "selected" : ""}"
             data-pick-day="${esc(iso)}" title="${esc(tipLines.join("\n"))}">
          <div class="cal-date num">${mmdd}${isTodayBjt ? `<span class="cal-today-tag">今</span>` : ""}</div>
          <div class="cal-mid ${daySubsEt.length ? "has-sub" : "empty"}">${daySubsEt.length ? `★${daySubsEt.length > 1 ? daySubsEt.length : ""}` : "·"}</div>
          ${runsHtml}
        </div>
      `;
    }
    const grid = document.getElementById("dailyCalGrid");
    grid.innerHTML = html;
    grid.querySelectorAll("[data-pick-day]").forEach(el => {
      el.onclick = () => {
        selectedBjtDate = el.dataset.pickDay;
        dailyFilter = "all";
        dailyErrTagFilter = "";
        renderDailyView();
      };
    });
  }

  function renderDailyView() {
    renderDailyCalendar();
    const iso = selectedBjtDate;
    const diff = dayDiff(M.today_bjt, iso);
    const relLabel = diff === 0 ? "今天" : (diff === 1 ? "昨天" : (diff > 1 ? `${diff} 天前` : `${-diff} 天后`));
    const dayAlphas = (ALPHAS_BY_BJT[iso] || []).slice();
    const dayPassing = dayAlphas.filter(a => a.is_passing);
    const dayUsable = dayAlphas.filter(a => a.status !== "ACTIVE" && a.is_passing && corrOk(a));
    const dayActive = dayAlphas.filter(a => a.status === "ACTIVE");
    const dayFailed = dayAlphas.filter(a => !a.is_passing || (a.status !== "ACTIVE" && !corrOk(a)));
    const dayDatasets = Array.from(new Set(dayAlphas.flatMap(a => a.datasets || [])));
    const daySubsEt = SUBS.filter(x => x.et_date === iso);

    // Header Bar
    document.getElementById("dailyHeaderBar").innerHTML = `
      <div class="day-title">
        <span>📅 北京时间 ${esc(iso)}</span>
        <span class="pill ${diff === 0 ? "pill-sage" : "pill-slate"}">${esc(relLabel)}</span>
        ${daySubsEt.length ? `<span class="pill pill-amber">★ 美东同日正式提交 ${daySubsEt.length} 条：${daySubsEt.map(x => esc(x.id)).join(", ")}</span>` : ""}
      </div>
      <div style="display:flex;gap:6px;align-items:center;">
        <button class="btn btn-sm" id="btnPrevDay">← 前一天</button>
        ${iso !== M.today_bjt ? `<button class="btn btn-primary btn-sm" id="btnGoToday">回到今天</button>` : ""}
        <button class="btn btn-sm" id="btnNextDay" ${iso >= M.today_bjt ? "disabled" : ""}>后一天 →</button>
      </div>
    `;
    document.getElementById("btnPrevDay").onclick = () => { selectedBjtDate = shiftIsoDate(iso, -1); dailyFilter = "all"; dailyErrTagFilter = ""; renderDailyView(); };
    const btnToday = document.getElementById("btnGoToday");
    if (btnToday) btnToday.onclick = () => { selectedBjtDate = M.today_bjt; dailyFilter = "all"; dailyErrTagFilter = ""; renderDailyView(); };
    document.getElementById("btnNextDay").onclick = () => { if (iso < M.today_bjt) { selectedBjtDate = shiftIsoDate(iso, 1); dailyFilter = "all"; dailyErrTagFilter = ""; renderDailyView(); } };

    // 4 KPIs
    const bestToday = dayAlphas.reduce((best, a) => (!best || (a.fitness || -9) > (best.fitness || -9)) ? a : best, null);
    document.getElementById("dailyKpis").innerHTML = `
      <div class="card">
        <div class="kpi-label">当日模拟（北京时间）</div>
        <div class="kpi-val num">${dayAlphas.length}</div>
        <div class="kpi-foot">${dayAlphas.length ? `最高 Fitness：${bestToday ? fmtNum(bestToday.fitness) + " (" + bestToday.id + ")" : "—"}` : "当日无回测记录"}</div>
      </div>
      <div class="card">
        <div class="kpi-label">IS 过线（PASS）</div>
        <div class="kpi-val num" style="color:${dayPassing.length ? "var(--sage)" : "var(--text-3)"};">${dayPassing.length}</div>
        <div class="kpi-foot">通过率：${dayAlphas.length ? Math.round(dayPassing.length * 100 / dayAlphas.length) + "%" : "—"} · 已上线 ${dayActive.length} 条</div>
      </div>
      <div class="card">
        <div class="kpi-label">可用低相关候选 (&lt;0.70)</div>
        <div class="kpi-val num" style="color:${dayUsable.length ? "var(--amber)" : "var(--text-3)"};">${dayUsable.length}</div>
        <div class="kpi-foot">其中 GOOD：${dayUsable.filter(a => a.grade === "GOOD" || a.grade === "EXCELLENT").length} 条</div>
      </div>
      <div class="card">
        <div class="kpi-label">涉及数据集</div>
        <div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:5px;">
          ${dayDatasets.length ? dayDatasets.map(d => `<span class="pill pill-plum">${esc(d)}</span>`).join("") : `<span class="card-sub">无</span>`}
        </div>
      </div>
    `;

    // Middle Card: Daily Mining Outline & Pitfalls
    const histEntries = HISTORY_BY_BJT[iso] || [];
    const pbDatasets = Array.from(new Set([...dayDatasets, ...histEntries.flatMap(h => h.datasets || [])])).filter(d => MINING_DS_MAP[d]);
    const errCounts = {};
    for (const a of dayFailed) {
      for (const t of (a.error_tags || [])) errCounts[t] = (errCounts[t] || 0) + 1;
    }
    const errTagsSorted = Object.entries(errCounts).sort((x, y) => y[1] - x[1]);

    let outlineHtml = `
      <div class="card-title">
        <span>🧭 当日挖掘思维 &amp; 踩坑复盘</span>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          ${pbDatasets.map(ds => `<button class="btn btn-sm" data-open-playbook="${esc(ds)}">查看 ${esc(ds)} 完整剧本 →</button>`).join("")}
        </div>
      </div>
    `;
    if (histEntries.length) {
      outlineHtml += histEntries.map(h => {
        const topBullets = h.bullets.slice(0, 4);
        const restBullets = h.bullets.slice(4);
        return `
          <div style="border-left:3px solid var(--accent);padding-left:12px;margin-bottom:10px;">
            <div style="font-weight:750;font-size: calc(13.25px * var(--fs));margin-bottom:5px;">${annotateMarkdownText(h.title)}</div>
            <ul style="margin:0;padding-left:18px;font-size: calc(12.5px * var(--fs));color:var(--text-2);display:flex;flex-direction:column;gap:4px;">
              ${topBullets.map(b => `<li>${annotateMarkdownText(b)}</li>`).join("")}
            </ul>
            ${restBullets.length ? `
              <details style="margin-top:6px;font-size: calc(12.25px * var(--fs));color:var(--text-2);">
                <summary style="cursor:pointer;color:var(--slate);font-weight:650;">展开其余 ${restBullets.length} 条详细复盘</summary>
                <ul style="margin:5px 0 0;padding-left:18px;display:flex;flex-direction:column;gap:4px;">
                  ${restBullets.map(b => `<li>${annotateMarkdownText(b)}</li>`).join("")}
                </ul>
              </details>
            ` : ""}
          </div>
        `;
      }).join("");
    } else if (dayAlphas.length) {
      outlineHtml += `<div style="font-size: calc(12.75px * var(--fs));color:var(--text-2);">当天共在 <strong>${esc(dayDatasets.join("、") || "未知数据集")}</strong> 跑了 <strong>${dayAlphas.length}</strong> 条模拟，其中 <strong>${dayPassing.length}</strong> 条过线（<strong>${dayUsable.length}</strong> 条低相关可用）。暂无单独撰写的 SKILL.md 复盘日志。</div>`;
    } else {
      outlineHtml += `<div style="font-size: calc(12.75px * var(--fs));color:var(--text-3);">北京时间 ${esc(iso)} 没有回测记录。点击上方日历中带数字的日期即可查看当天的挖掘记录。</div>`;
    }

    if (errTagsSorted.length) {
      outlineHtml += `
        <div style="margin-top:10px;padding-top:10px;border-top:1px dashed var(--border);display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <span style="font-size: calc(12px * var(--fs));font-weight:700;color:var(--rust);">当日踩坑分布（点击筛选下方列表）：</span>
          ${errTagsSorted.map(([t, cnt]) =>
            `<button class="chip ${dailyErrTagFilter === t ? "active" : ""}" data-daily-err="${esc(t)}">${esc(ERR_LABELS[t] || t)} ×${cnt}</button>`
          ).join("")}
          ${dailyErrTagFilter ? `<button class="btn btn-sm" id="btnClearDailyErr">清除筛选</button>` : ""}
        </div>
      `;
    }
    const outlineCard = document.getElementById("dailyOutlineCard");
    outlineCard.innerHTML = outlineHtml;
    outlineCard.querySelectorAll("[data-daily-err]").forEach(btn => {
      btn.onclick = () => {
        dailyErrTagFilter = dailyErrTagFilter === btn.dataset.dailyErr ? "" : btn.dataset.dailyErr;
        renderDailyRuns();
        renderDailyView();
      };
    });
    const clrErr = document.getElementById("btnClearDailyErr");
    if (clrErr) clrErr.onclick = () => { dailyErrTagFilter = ""; renderDailyView(); };

    // Daily filter chips
    document.getElementById("dailyRunsTitle").textContent = `当日回测明细（共 ${dayAlphas.length} 条）`;
    const chips = [
      { id: "all", label: `全部 (${dayAlphas.length})` },
      { id: "usable", label: `可用低相关 (${dayUsable.length})` },
      { id: "pass", label: `全部过线 (${dayPassing.length})` },
      { id: "fail", label: `未过线/撞车 (${dayFailed.length})` },
    ];
    document.getElementById("dailyFilterChips").innerHTML = chips.map(c =>
      `<button class="chip ${dailyFilter === c.id ? "active" : ""}" data-df="${c.id}">${c.label}</button>`
    ).join("");
    document.getElementById("dailyFilterChips").querySelectorAll("[data-df]").forEach(b => {
      b.onclick = () => { dailyFilter = b.dataset.df; dailyErrTagFilter = ""; renderDailyView(); };
    });

    renderDailyRuns();
  }

  function renderDailyRuns() {
    const iso = selectedBjtDate;
    const sortMode = document.getElementById("dailySortSel").value;
    let list = (ALPHAS_BY_BJT[iso] || []).slice();
    if (dailyErrTagFilter) {
      list = list.filter(a => (a.error_tags || []).includes(dailyErrTagFilter));
    } else if (dailyFilter === "usable") {
      list = list.filter(a => a.status !== "ACTIVE" && a.is_passing && corrOk(a));
    } else if (dailyFilter === "pass") {
      list = list.filter(a => a.is_passing);
    } else if (dailyFilter === "fail") {
      list = list.filter(a => !a.is_passing || (a.status !== "ACTIVE" && !corrOk(a)));
    }

    const sortFn = sortMode === "time_desc"
      ? (a, b) => (b.ts_epoch || 0) - (a.ts_epoch || 0)
      : (a, b) => {
          const score = x => x.status === "ACTIVE" ? 3 : (x.is_passing && corrOk(x) ? 2 : (x.is_passing ? 1 : 0));
          return score(b) - score(a) || (b.fitness || -9) - (a.fitness || -9) || (b.sharpe || -9) - (a.sharpe || -9);
        };
    list.sort(sortFn);

    const wrap = document.getElementById("dailyRunsList");
    if (!list.length) {
      wrap.innerHTML = `<div class="card-sub" style="padding:12px 0;">当前筛选条件下暂无回测记录。</div>`;
      return;
    }

    if (dailyFilter === "all" && !dailyErrTagFilter && sortMode === "quality") {
      const good = list.filter(a => a.status === "ACTIVE" || (a.is_passing && corrOk(a)));
      const rest = list.filter(a => !(a.status === "ACTIVE" || (a.is_passing && corrOk(a))));
      let html = "";
      if (good.length) {
        html += `<div class="alpha-row-list">${good.map(a => renderAlphaRow(a)).join("")}</div>`;
      }
      if (rest.length) {
        html += `<div class="divider-label">未过线 / 撞车高相关回测（${rest.length} 条）</div>`;
        html += `<div class="alpha-row-list">${rest.map(a => renderAlphaRow(a)).join("")}</div>`;
      }
      wrap.innerHTML = html;
    } else {
      wrap.innerHTML = `<div class="alpha-row-list">${list.map(a => renderAlphaRow(a)).join("")}</div>`;
    }
  }
  document.getElementById("dailySortSel").addEventListener("change", renderDailyRuns);

  // =========================================================================
  // VIEW 2: CROSS-DAY CANDIDATE POOL
  // =========================================================================
  let poolDateFilter = "all";
  document.getElementById("poolTodayChip").textContent = `今天 (${M.today_bjt.slice(5)})`;

  // Populate pool & dataset dropdowns
  for (const sel of [document.getElementById("poolDsFilter"), document.getElementById("fieldDsFilter")]) {
    DATA.datasets.forEach(d => {
      const opt = document.createElement("option");
      opt.value = d.id;
      opt.textContent = `${d.id} (${d.zh})`;
      sel.appendChild(opt);
    });
  }

  function renderPoolView() {
    const ds = document.getElementById("poolDsFilter").value;
    const q = document.getElementById("poolSearch").value.trim().toLowerCase();
    const allUsable = DATA.alphas.filter(a => a.status !== "ACTIVE" && a.is_passing && corrOk(a));
    const poolMatch = a => {
      if (ds && !a.datasets.includes(ds)) return false;
      if (poolDateFilter === "today" && a.bjt_date !== M.today_bjt) return false;
      if (poolDateFilter === "3d" && (!a.bjt_date || dayDiff(M.today_bjt, a.bjt_date) > 2)) return false;
      if (poolDateFilter === "older" && a.bjt_date && dayDiff(M.today_bjt, a.bjt_date) <= 2) return false;
      if (q) {
        const n = getAlphaNote(a.id);
        if (!`${a.id} ${a.expression} ${a.dataset} ${a.core_formula_zh} ${n.title} ${n.user_note}`.toLowerCase().includes(q)) return false;
      }
      return true;
    };
    const filtered = allUsable.filter(poolMatch);
    const filteredIgnoringCorr = DATA.alphas.filter(a => a.status !== "ACTIVE" && poolMatch(a));

    const todayCnt = allUsable.filter(a => a.bjt_date === M.today_bjt).length;
    document.getElementById("poolSummarySub").textContent = `命中 ${filtered.length} / 共 ${allUsable.length} 条可用（其中今天 ${todayCnt} 条）`;

    // Ammo is counted by independent signal; parameter variants of one signal cannot all be submitted.
    const stock = DATA.stockpile;
    const matches = a => a && filteredIgnoringCorr.includes(a);
    const grpGood = stock.clusters.map(c => ALPHA_MAP[c.main]).filter(matches);
    const variantCnt = stock.clusters.reduce((n, c) => n + c.backups.length, 0);
    const weakIds = stock.clusters.filter(c => c.weak).map(c => c.main);
    const exemptIds = stock.clusters.filter(c => c.state === "exempt").map(c => c.main);
    const grpLowCorr = filtered.filter(a => !(a.grade === "GOOD" || a.grade === "EXCELLENT") && (a.max_corr == null || Math.abs(a.max_corr) < 0.60));
    const grpMidCorr = filtered.filter(a => !(a.grade === "GOOD" || a.grade === "EXCELLENT") && a.max_corr != null && Math.abs(a.max_corr) >= 0.60);

    const sections = [
      {
        title: "🚀 转正弹药（一个独立信号只算一颗）",
        sub: `${stock.raw_count} 颗 GOOD / EXCELLENT 去掉没过检查、被锁死和重复的，剩 ${stock.clusters.length} 个独立信号，最近一年也达标的 ${stock.strong_count} 个；另有 ${variantCnt} 个同信号变体不计数。`
          + (exemptIds.length ? ` 要靠「Sharpe 高 10%」例外才能交：${exemptIds.join("、")}。` : "")
          + (weakIds.length ? ` 最近一年偏弱：${weakIds.join("、")}。` : ""),
        items: grpGood,
      },
      { title: "💎 低相关候选（AVERAGE · |4Y相关| < 0.60）", sub: "签约前暂停提交，先留着", items: grpLowCorr },
      { title: "📦 其他候选（|4Y相关| ≥ 0.60）", sub: "压线可用，提交前建议再跑一次精确自相关确认", items: grpMidCorr },
    ];
    document.getElementById("poolGroupsWrap").innerHTML = sections.map(sec => `
      <div class="card">
        <div class="card-title">
          <span>${sec.title} <span class="pill pill-sage">${sec.items.length}</span></span>
          <span class="card-sub">${sec.sub}</span>
        </div>
        ${sec.items.length
          ? `<div class="alpha-row-list">${sec.items.map(a => renderAlphaRow(a, { showDate: true })).join("")}</div>`
          : `<div class="card-sub">当前筛选条件下暂无此档位候选。</div>`}
      </div>
    `).join("");
  }

  document.getElementById("poolDateChips").addEventListener("click", e => {
    const b = e.target.closest("[data-pd]"); if (!b) return;
    poolDateFilter = b.dataset.pd;
    document.querySelectorAll("#poolDateChips .chip").forEach(c => c.classList.toggle("active", c.dataset.pd === poolDateFilter));
    renderPoolView();
  });
  ["poolDsFilter", "poolSearch"].forEach(id => document.getElementById(id).addEventListener("input", renderPoolView));

  // =========================================================================
  // VIEW 3: ACTIVE PORTFOLIO
  // =========================================================================
  const CHART_COLORS = ["#2D6E4E", "#355876", "#B54733", "#9E6816", "#704269", "#4E7A72", "#8E5A3B"];
  const pnlCandidates = DATA.alphas.filter(a => a.pnl_series && a.pnl_series.length > 5 && (a.status === "ACTIVE" || a.is_passing)).slice(0, 10);
  const selectedPnlIds = new Set(pnlCandidates.filter(a => a.status === "ACTIVE").map(a => a.id));
  if (selectedPnlIds.size === 0 && pnlCandidates[0]) selectedPnlIds.add(pnlCandidates[0].id);

  function renderPortfolio() {
    const activeAtom = DATA.alphas.filter(a => a.status === "ACTIVE" && a.single_dataset).length;
    const maxCorrColor = Math.abs(M.max_active_pair_corr) >= 0.7 ? "var(--rust)" : (Math.abs(M.max_active_pair_corr) >= 0.6 ? "var(--amber)" : "var(--sage)");
    document.getElementById("overviewKpis").innerHTML = `
      <div class="card">
        <div class="kpi-label">已上线 ACTIVE 因子</div>
        <div class="kpi-val num" style="color:var(--sage);">${M.active_count}</div>
        <div class="kpi-foot">单数据集 ATOM：${activeAtom}/${M.active_count} · 可用候选 ${M.usable_pool_count} 条</div>
      </div>
      <div class="card">
        <div class="kpi-label">累计实测追踪</div>
        <div class="kpi-val num">${M.total_alphas}</div>
        <div class="kpi-foot">已探索 ${M.explored_datasets}/${M.total_datasets} 数据集 · ${M.total_fields} 字段</div>
      </div>
      <div class="card">
        <div class="kpi-label">已上线最高 4Y 日收益自相关</div>
        <div class="kpi-val num" style="color:${maxCorrColor};">${fmtNum(M.max_active_pair_corr, 3)}</div>
        <div class="kpi-foot">${M.max_active_pair.length === 2 ? M.max_active_pair.join(" vs ") : "—"}（安全线 &lt;0.70）</div>
      </div>
      <div class="card">
        <div class="kpi-label">美东 Streak 连续天数</div>
        <div class="kpi-val num" style="color:${M.today_et_done ? "var(--sage)" : "var(--amber)"};">${M.streak_days} 天</div>
        <div class="kpi-foot">美东 ${M.today_et}：${M.today_et_done ? "已打卡 ✅" : "待模拟 ⏳"}</div>
      </div>
      <div class="card">
        <div class="kpi-label">弹药（独立信号）</div>
        <div class="kpi-val num">${DATA.stockpile.clusters.length}</div>
        <div class="kpi-foot">最近一年也达标 ${DATA.stockpile.strong_count} 个 · 变体合计 ${DATA.stockpile.raw_count} 颗</div>
      </div>
    `;

    const activeRows = DATA.alphas.filter(a => a.status === "ACTIVE");
    document.getElementById("activeTableWrap").innerHTML = `
      <table>
        <thead><tr><th>Alpha</th><th>等级</th><th>数据集 / 宇宙</th><th class="r">Sharpe</th><th class="r">Fitness</th><th class="r">TO</th><th class="r">最大自相关</th></tr></thead>
        <tbody>
          ${activeRows.map(a => `
            <tr style="cursor:pointer;" data-open-alpha="${esc(a.id)}">
              <td><strong class="mono">${esc(a.id)}</strong><div class="card-sub">${esc(getAlphaNote(a.id).title || a.analysis.fields[0] || "")}</div></td>
              <td><span class="pill ${a.grade==="EXCELLENT"||a.grade==="GOOD"?"pill-amber":"pill-sage"}">${esc(a.grade)}</span></td>
              <td><span class="pill pill-plum">${esc(a.dataset)}</span> <span class="card-sub">${esc(a.settings.universe)}</span></td>
              <td class="r num"><strong>${fmtNum(a.sharpe)}</strong></td>
              <td class="r num"><strong>${fmtNum(a.fitness)}</strong></td>
              <td class="r num">${fmtPct(a.turnover, 1)}</td>
              <td class="r num" style="color:${a.max_corr!=null&&Math.abs(a.max_corr)>=0.65?"var(--amber)":"var(--sage)"};">${a.max_corr!=null?fmtNum(a.max_corr,2):"—"}</td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    `;

    document.getElementById("pyramidTableWrap").innerHTML = `
      <table>
        <thead><tr><th>大类</th><th class="r">倍率</th><th class="r">ACTIVE</th><th class="r">已测</th><th>数据集</th><th>状态</th></tr></thead>
        <tbody>
          ${DATA.pyramids.map(p => {
            const adv = p.active_count === 0 && p.multiplier >= 1.3 ? `<span class="pill pill-amber">最高优空白</span>`
              : p.active_count === 0 ? `<span class="pill pill-slate">待开拓</span>`
              : `<span class="pill pill-sage">已占 ${p.active_count} 坑</span>`;
            const dsHtml = p.datasets.map(dsId => {
              const closed = MINING_DS_MAP[dsId] && MINING_DS_MAP[dsId].outcome === "stopped";
              return closed
                ? `<span style="color:var(--rust);text-decoration:line-through;" title="已关停止损">${esc(dsId)}</span><span title="已关停止损">⛔</span>`
                : esc(dsId);
            }).join(", ");
            return `<tr>
              <td><strong>${esc(p.name)}</strong> <span class="card-sub">${esc(p.zh)}</span></td>
              <td class="r num"><span class="pill ${p.multiplier>=1.3?"pill-amber":p.multiplier>=1.2?"pill-slate":""}">${p.multiplier.toFixed(1)}x</span></td>
              <td class="r num"><strong>${p.active_count}</strong></td>
              <td class="r num">${p.tested_count}</td>
              <td class="mono card-sub">${dsHtml}</td>
              <td>${adv}</td>
            </tr>`;
          }).join("")}
        </tbody>
      </table>
    `;

    renderPnlChart();
    renderHeatmap();
  }

  function renderPnlChart() {
    const leg = document.getElementById("pnlLegend");
    leg.innerHTML = pnlCandidates.map((a, idx) => {
      const col = CHART_COLORS[idx % CHART_COLORS.length];
      return `<label class="legend-chk">
        <input type="checkbox" data-pnl-id="${esc(a.id)}" ${selectedPnlIds.has(a.id)?"checked":""} style="margin:0;" />
        <span class="legend-dot" style="background:${col};"></span>
        <span class="mono" style="font-weight:700;">${esc(a.id)}</span>
        <span class="card-sub">${esc(a.dataset)}</span>
      </label>`;
    }).join("");
    leg.querySelectorAll("input[data-pnl-id]").forEach(inp => {
      inp.onchange = () => { if (inp.checked) selectedPnlIds.add(inp.dataset.pnlId); else selectedPnlIds.delete(inp.dataset.pnlId); drawPnlSvg(); };
    });
    drawPnlSvg();
  }
  function drawPnlSvg() {
    const svg = document.getElementById("pnlSvg");
    const activeSeries = pnlCandidates.map((a, idx) => ({ a, col: CHART_COLORS[idx % CHART_COLORS.length] })).filter(item => selectedPnlIds.has(item.a.id));
    if (!activeSeries.length) { svg.innerHTML = `<text x="320" y="130" text-anchor="middle" fill="var(--text-3)">请勾选至少 1 条 Alpha</text>`; return; }
    const W = 640, H = 260, padL = 54, padR = 14, padT = 14, padB = 26;
    let minV = 0, maxV = 0;
    for (const s of activeSeries) for (const v of s.a.pnl_series) { if (v < minV) minV = v; if (v > maxV) maxV = v; }
    if (maxV === minV) { maxV += 1; minV -= 1; }
    const rng = maxV - minV; minV -= rng * 0.06; maxV += rng * 0.06;
    const xOf = (i, len) => padL + (i / Math.max(len - 1, 1)) * (W - padL - padR);
    const yOf = v => padT + (1 - (v - minV) / (maxV - minV)) * (H - padT - padB);
    let html = "";
    for (let g = 0; g <= 4; g++) {
      const val = minV + (g / 4) * (maxV - minV), y = yOf(val);
      html += `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W-padR}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-dasharray="3,3" />`;
      html += `<text x="${padL-6}" y="${(y+4).toFixed(1)}" text-anchor="end" fill="var(--text-3)" style="font-size:11px">${(val/1e6).toFixed(1)}M</text>`;
    }
    const y0 = yOf(0);
    if (y0 >= padT && y0 <= H - padB) html += `<line x1="${padL}" y1="${y0.toFixed(1)}" x2="${W-padR}" y2="${y0.toFixed(1)}" stroke="var(--border-strong)" stroke-width="1.2" />`;
    ["2019", "2020", "2021", "2022", "2023"].forEach((yr, idx) => {
      const x = padL + (idx / 4) * (W - padL - padR);
      html += `<text x="${x.toFixed(1)}" y="${H-7}" text-anchor="middle" fill="var(--text-3)" style="font-size:11px">${yr}</text>`;
    });
    for (const { a, col } of activeSeries) {
      const pts = a.pnl_series.map((v, i) => `${xOf(i, a.pnl_series.length).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
      html += `<polyline fill="none" stroke="${col}" stroke-width="2.1" stroke-linejoin="round" points="${pts}" />`;
    }
    svg.innerHTML = html;
  }
  function corrBg(v) {
    if (v == null || v === 1) return "background:var(--bg-sub);color:var(--text-3);";
    const av = Math.abs(v);
    if (av >= 0.70) return "background:var(--rust-bg);color:var(--rust);";
    if (av >= 0.50) return "background:var(--amber-bg);color:var(--amber);";
    return "background:var(--sage-bg);color:var(--sage);";
  }
  function renderHeatmap() {
    const cm = DATA.corr_matrix;
    if (!cm.ids.length) { document.getElementById("heatmapWrap").innerHTML = `<div class="card-sub">暂无相关性数据</div>`; return; }
    let html = `<table class="hm-table"><thead><tr><th></th>`;
    for (const m of cm.meta) html += `<th><div class="mono">${esc(m.id)}</div><div class="card-sub">${esc(m.dataset)}</div></th>`;
    html += `</tr></thead><tbody>`;
    cm.ids.forEach((idA, i) => {
      html += `<tr><th style="text-align:right;padding-right:6px;"><span class="mono">${esc(idA)}</span> ${cm.meta[i].status==="ACTIVE"?'<span style="color:var(--sage);">●</span>':""}</th>`;
      cm.ids.forEach((idB, j) => {
        const val = cm.values[i][j];
        html += `<td class="hm-cell num" style="${corrBg(val)}" data-hm-a="${esc(idA)}" data-hm-b="${esc(idB)}" data-hm-v="${val==null?"":val}">${val==null?"—":(i===j?"1.00":val.toFixed(2))}</td>`;
      });
      html += `</tr>`;
    });
    html += `</tbody></table>`;
    const wrap = document.getElementById("heatmapWrap");
    wrap.innerHTML = html;
    wrap.querySelectorAll(".hm-cell").forEach(cell => {
      cell.onclick = () => {
        const a = ALPHA_MAP[cell.dataset.hmA], b = ALPHA_MAP[cell.dataset.hmB], v = cell.dataset.hmV;
        if (!a || !b) return;
        document.getElementById("heatmapDetail").innerHTML =
          `<strong>${esc(a.id)}</strong> (${esc(a.dataset)}) vs <strong>${esc(b.id)}</strong> (${esc(b.dataset)})：4Y 日收益相关 = <strong class="num">${v ? Number(v).toFixed(4) : "—"}</strong>`;
      };
    });
  }

  // =========================================================================
  // UTILITY 1: DATASETS & 4,367 FIELDS
  // =========================================================================
  let selectedDs = "", dsStateFilter = "all", fieldPage = 0;
  const FIELD_PAGE_SIZE = 50;
  function isDatasetClosed(dsId) {
    const pb = MINING_DS_MAP[dsId];
    return Boolean(pb && pb.outcome === "stopped");
  }
  function renderDatasets() {
    const closedCnt = DATA.datasets.filter(d => isDatasetClosed(d.id)).length;
    const openCnt = DATA.datasets.length - closedCnt;
    const chipsWrap = document.getElementById("dsStateFilterChips");
    if (chipsWrap) {
      chipsWrap.innerHTML = [
        { id: "all", label: `全部 (${DATA.datasets.length})` },
        { id: "open", label: `可挖掘 (${openCnt})` },
        { id: "closed", label: `⛔ 已关停 (${closedCnt})` },
      ].map(c => `<button class="chip ${dsStateFilter === c.id ? "active" : ""}" data-ds-st="${c.id}">${c.label}</button>`).join("");
      chipsWrap.querySelectorAll("[data-ds-st]").forEach(btn => {
        btn.onclick = () => { dsStateFilter = btn.dataset.dsSt; renderDatasets(); };
      });
    }
    const visibleList = DATA.datasets.filter(d => {
      const closed = isDatasetClosed(d.id);
      if (dsStateFilter === "open" && closed) return false;
      if (dsStateFilter === "closed" && !closed) return false;
      return true;
    });
    const grid = document.getElementById("datasetGrid");
    grid.innerHTML = visibleList.map(d => {
      const pct = d.total_fields ? Math.min(100, Math.round((d.tested_fields / d.total_fields) * 1000) / 10) : 0;
      const pb = MINING_DS_MAP[d.id];
      const closed = isDatasetClosed(d.id);
      const closedReason = closed ? (pb.one_liner_plain || pb.one_liner || pb.outcome_label || "已止损关停") : "";
      return `
        <div class="ds-card ${selectedDs === d.id ? "active" : ""} ${closed ? "is-closed" : ""}" data-ds-pick="${esc(d.id)}">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
            <strong class="mono" style="${closed ? "text-decoration:line-through;color:var(--text-2);" : ""}">${esc(d.id)}</strong>
            <div style="display:flex;gap:4px;align-items:center;">
              ${closed ? `<span class="pill pill-rust">⛔ 已关停</span>` : ""}
              <span class="pill ${d.multiplier>=1.3?"pill-amber":d.multiplier>=1.2?"pill-slate":""}">${d.multiplier.toFixed(1)}x</span>
            </div>
          </div>
          <div class="card-sub" style="margin:3px 0 7px;">${esc(d.zh)}</div>
          <div style="display:flex;gap:5px;flex-wrap:wrap;">
            ${d.active_alphas ? `<span class="pill pill-sage">ACTIVE ${d.active_alphas}</span>` : ""}
            ${d.tested_alphas ? `<span class="pill pill-slate">已测 ${d.tested_alphas}</span>` : `<span class="pill">未实测</span>`}
          </div>
          ${closedReason ? `<div class="ds-closed-note" title="${esc(closedReason)}">${esc(closedReason.length > 52 ? closedReason.slice(0, 52) + "…" : closedReason)}</div>` : ""}
          <div style="display:flex;justify-content:space-between;font-size: calc(11.5px * var(--fs));color:var(--text-3);margin-top:6px;">
            <span>字段 ${d.tested_fields}/${d.total_fields}</span>
            <span>最高 Sh: <strong>${d.best_sharpe != null ? d.best_sharpe.toFixed(2) : "—"}</strong></span>
          </div>
          <div class="prog-bar"><div class="prog-fill" style="width:${Math.max(pct, d.tested_fields ? 4 : 0)}%;${closed ? "background:var(--rust);" : ""}"></div></div>
          ${pb ? `<div style="margin-top:7px;display:flex;justify-content:flex-end;"><button class="btn btn-sm" data-open-playbook="${esc(d.id)}">${closed ? "查看关停复盘 →" : "查看挖掘剧本 →"}</button></div>` : ""}
        </div>
      `;
    }).join("");
    grid.querySelectorAll(".ds-card").forEach(el => {
      el.onclick = e => {
        if (e.target.closest("[data-open-playbook]")) return;
        selectedDs = selectedDs === el.dataset.dsPick ? "" : el.dataset.dsPick;
        document.getElementById("fieldDsFilter").value = selectedDs;
        fieldPage = 0; renderDatasets(); renderFieldTable();
      };
    });
  }
  document.getElementById("btnResetDs").onclick = () => { selectedDs = ""; dsStateFilter = "all"; document.getElementById("fieldDsFilter").value = ""; fieldPage = 0; renderDatasets(); renderFieldTable(); };

  function renderFieldTable() {
    const q = document.getElementById("fieldSearch").value.trim().toLowerCase();
    const ds = document.getElementById("fieldDsFilter").value;
    const st = document.getElementById("fieldStatusFilter").value;
    const tp = document.getElementById("fieldTypeFilter").value;
    const sort = document.getElementById("fieldSort").value;

    const list = DATA.fields.filter(f => {
      if (ds && f[1] !== ds) return false;
      if (tp && f[3] !== tp) return false;
      const fs = DATA.field_status[f[0]];
      const hasNote = Boolean(getFieldNote(f[0]));
      if (st === "active" && !(fs && fs.active > 0)) return false;
      if (st === "tested" && !(fs && fs.tested > 0)) return false;
      if (st === "queued" && !(fs && fs.queued)) return false;
      if (st === "unexplored" && (fs && (fs.tested > 0 || fs.queued))) return false;
      if (st === "noted" && !hasNote) return false;
      if (q && !`${f[0]} ${f[6]} ${f[7] || ""} ${getFieldNote(f[0])}`.toLowerCase().includes(q)) return false;
      return true;
    });
    list.sort((a, b) => {
      if (sort === "cov_desc") return b[4] - a[4] || b[5] - a[5];
      if (sort === "id_asc") return a[0].localeCompare(b[0]);
      if (sort === "tested_desc") {
        const fa = DATA.field_status[a[0]], fb = DATA.field_status[b[0]];
        return (fb ? fb.active*1000 + fb.tested*10 : 0) - (fa ? fa.active*1000 + fa.tested*10 : 0) || b[5] - a[5];
      }
      return b[5] - a[5] || b[4] - a[4];
    });
    const totalPages = Math.max(1, Math.ceil(list.length / FIELD_PAGE_SIZE));
    if (fieldPage >= totalPages) fieldPage = totalPages - 1;
    const slice = list.slice(fieldPage * FIELD_PAGE_SIZE, (fieldPage + 1) * FIELD_PAGE_SIZE);
    document.getElementById("fieldCountInfo").textContent = `命中 ${list.length} / ${DATA.fields.length}`;
    document.getElementById("fieldPageInfo").textContent = `第 ${fieldPage + 1} / ${totalPages} 页`;
    document.getElementById("btnFieldPrev").disabled = fieldPage === 0;
    document.getElementById("btnFieldNext").disabled = fieldPage >= totalPages - 1;

    document.getElementById("fieldTableWrap").innerHTML = `
      <table>
        <thead><tr><th>字段 ID</th><th>数据集</th><th>类型</th><th>状态</th><th class="r">覆盖率</th><th class="r">热度</th><th>说明 / 笔记</th></tr></thead>
        <tbody>
          ${slice.map(f => {
            const fs = DATA.field_status[f[0]], note = getFieldNote(f[0]);
            let stHtml = `<span class="pill">未探索</span>`;
            if (fs && fs.active > 0) stHtml = `<span class="pill pill-sage">ACTIVE (${fs.active})</span>`;
            else if (fs && fs.tested > 0) stHtml = `<span class="pill pill-slate">已测 ${fs.tested} · Sh ${fmtNum(fs.best_sharpe)}</span>`;
            else if (fs && fs.queued) stHtml = `<span class="pill pill-amber">队列待测</span>`;
            return `<tr style="cursor:pointer;" data-open-field="${esc(f[0])}">
              <td class="mono" style="font-weight:700;color:var(--plum);">${esc(f[0])}</td>
              <td class="mono">${esc(f[1])}</td>
              <td><span class="pill">${esc(f[3])}</span></td>
              <td>${stHtml}</td>
              <td class="r num">${Math.round(f[4]*100)}%</td>
              <td class="r num">${f[5].toLocaleString()}</td>
              <td style="max-width:380px;">${note ? `<div style="color:var(--sage);font-weight:600;">📝 ${esc(note)}</div>` : ""}<div class="card-sub">${esc(f[6] || "—")}</div>${f[7] ? `<div style="margin-top:2px;font-size:calc(12px * var(--fs));color:var(--text-1);">${esc(f[7])}</div>` : ""}</td>
            </tr>`;
          }).join("")}
        </tbody>
      </table>
    `;
  }
  ["fieldSearch", "fieldDsFilter", "fieldStatusFilter", "fieldTypeFilter", "fieldSort"].forEach(id => {
    document.getElementById(id).addEventListener("input", () => {
      if (id === "fieldDsFilter") { selectedDs = document.getElementById(id).value; renderDatasets(); }
      fieldPage = 0; renderFieldTable();
    });
  });
  document.getElementById("btnFieldPrev").onclick = () => { if (fieldPage > 0) { fieldPage--; renderFieldTable(); } };
  document.getElementById("btnFieldNext").onclick = () => { fieldPage++; renderFieldTable(); };

  function openFieldModal(fid) {
    const f = FIELD_MAP[fid]; if (!f) return;
    const fs = DATA.field_status[fid] || { alpha_ids: [] };
    const note = getFieldNote(fid);
    const body = document.getElementById("fieldModalBody");
    body.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:start;gap:10px;">
        <div>
          <div class="mono" style="font-size: calc(16px * var(--fs));font-weight:800;color:var(--plum);">${esc(f.id)}</div>
          <div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;">
            <span class="pill pill-slate">${esc(f.ds)}</span><span class="pill">${esc(f.type)}</span>
            <span class="pill">覆盖 ${Math.round(f.cov*100)}%</span><span class="pill">alphaCount ${f.ac.toLocaleString()}</span>
          </div>
        </div>
        <button class="btn btn-sm" id="btnCloseFieldModal">关闭</button>
      </div>
      <div style="margin-top:12px;"><div class="kpi-label">平台原版说明</div><div class="code-box" style="font-family:inherit;">${esc(f.desc || "无描述")}</div></div>
      <div style="margin-top:10px;"><div class="kpi-label">中文解释</div><div class="code-box" style="font-family:inherit;background:var(--bg-elev);border-left:3px solid var(--sage);">${esc(f.desc_zh || "暂无中文解释")}</div></div>
      <div style="margin-top:12px;">
        <div class="kpi-label">使用过该字段的本地 Alpha（${fs.alpha_ids.length} 条）</div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:4px;">
          ${fs.alpha_ids.length ? fs.alpha_ids.map(aid => `<button class="btn btn-sm" data-modal-alpha="${esc(aid)}">${esc(aid)} ${ALPHA_MAP[aid]?`(Sh ${fmtNum(ALPHA_MAP[aid].sharpe)})`:""}</button>`).join("") : `<span class="card-sub">尚未实测</span>`}
        </div>
      </div>
      <div style="margin-top:12px;">
        <div class="kpi-label">我的字段笔记（自动存浏览器 localStorage）</div>
        <textarea id="fieldNoteInput" placeholder="记录字段直觉、坑点或最佳窗口...">${esc(note)}</textarea>
        <div style="margin-top:8px;display:flex;justify-content:flex-end;gap:8px;">
          <button class="btn btn-sm" id="btnCopyFieldId">复制字段名</button>
          <button class="btn btn-primary btn-sm" id="btnSaveFieldNote">保存笔记</button>
        </div>
      </div>
    `;
    document.getElementById("fieldModalBackdrop").classList.add("open");
    document.getElementById("btnCloseFieldModal").onclick = () => document.getElementById("fieldModalBackdrop").classList.remove("open");
    document.getElementById("btnCopyFieldId").onclick = () => { navigator.clipboard?.writeText(f.id); showToast("已复制：" + f.id); };
    document.getElementById("btnSaveFieldNote").onclick = () => {
      LOCAL_NOTES.fields[f.id] = document.getElementById("fieldNoteInput").value.trim();
      saveLocalNotes(LOCAL_NOTES); renderFieldTable(); showToast("已保存字段笔记：" + f.id);
    };
    body.querySelectorAll("[data-modal-alpha]").forEach(btn => {
      btn.onclick = () => { document.getElementById("fieldModalBackdrop").classList.remove("open"); openAlphaDrawer(btn.dataset.modalAlpha); };
    });
  }
  document.getElementById("fieldModalBackdrop").onclick = e => { if (e.target.id === "fieldModalBackdrop") e.target.classList.remove("open"); };

  // =========================================================================
  // UTILITY 2: TOOLBOX (ERRORS, TEMPLATES, PLAYBOOKS, QUEUE)
  // =========================================================================
  function switchToolboxSub(subId) {
    document.querySelectorAll("#toolboxSubtabs .subtab-btn").forEach(b => b.classList.toggle("active", b.dataset.sub === subId));
    document.querySelectorAll("#view-toolbox .subpane").forEach(p => p.classList.toggle("active", p.id === "sub-" + subId));
  }
  document.getElementById("toolboxSubtabs").addEventListener("click", e => {
    const b = e.target.closest(".subtab-btn"); if (!b) return;
    switchToolboxSub(b.dataset.sub);
  });

  // Subpane 1: Errors
  let activeErrFilter = "ALL";
  function renderErrors() {
    const tagCounts = { ALL: ERROR_ALPHAS.length };
    for (const a of ERROR_ALPHAS) for (const t of a.error_tags) tagCounts[t] = (tagCounts[t] || 0) + 1;
    const chips = document.getElementById("errorFilterChips");
    chips.innerHTML = Object.keys(ERR_LABELS).filter(k => k === "ALL" || tagCounts[k])
      .map(k => `<button class="chip ${activeErrFilter===k?"active":""}" data-err-tag="${k}">${ERR_LABELS[k]} (${tagCounts[k]||0})</button>`).join("");
    chips.querySelectorAll("[data-err-tag]").forEach(b => { b.onclick = () => { activeErrFilter = b.dataset.errTag; renderErrors(); }; });

    const filtered = activeErrFilter === "ALL" ? ERROR_ALPHAS.slice() : ERROR_ALPHAS.filter(a => a.error_tags.includes(activeErrFilter));
    filtered.sort((a, b) => (b.ts_epoch || 0) - (a.ts_epoch || 0));
    document.getElementById("errorCountInfo").textContent = `展示 ${Math.min(40, filtered.length)} / ${filtered.length} 条（按最新排序）`;

    document.getElementById("errorCardsWrap").innerHTML = filtered.slice(0, 40).map(a => {
      const n = getAlphaNote(a.id);
      return `
        <div class="card" style="padding:12px 14px;cursor:pointer;" data-open-alpha="${esc(a.id)}">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
            <div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;">
              <strong class="mono">${esc(a.id)}</strong>
              <span class="pill pill-plum">${esc(a.dataset)}</span>
              ${renderDateBadge(a.bjt_date)}
            </div>
            <div style="display:flex;gap:4px;flex-wrap:wrap;">
              ${a.error_tags.slice(0, 2).map(t => `<span class="pill pill-rust">${esc(ERR_LABELS[t] || t)}</span>`).join("")}
            </div>
          </div>
          ${n.title ? `<div style="font-weight:700;font-size: calc(12.5px * var(--fs));margin-top:5px;">${esc(n.title)}</div>` : ""}
          <div class="rac-formula" style="margin-top:6px;">${esc(a.core_formula_zh || a.expression)}</div>
          <div style="display:flex;gap:10px;font-size: calc(12px * var(--fs));margin-top:6px;color:var(--text-2);" class="num">
            <span>Sh <strong>${fmtNum(a.sharpe)}</strong></span>
            <span>Fit <strong>${fmtNum(a.fitness)}</strong></span>
            <span>TO ${fmtPct(a.turnover, 1)}</span>
            <span>DD ${fmtPct(a.drawdown, 1)}</span>
          </div>
          <div style="margin-top:6px;">${renderStuckBox(n.takeaway || (a.stuck_auto && a.stuck_auto.text) || "", (a.stuck_auto && a.stuck_auto.tone) || "fail")}</div>
          ${renderRawFormulaToggle(a.expression)}
        </div>
      `;
    }).join("");
  }

  // Subpane 2: Templates & Diagnostics
  function renderTemplatesAndRules() {
    const sk = DATA.skill, pp = DATA.playbook_plain || {};
    const plainTpls = pp.templates || [], plainDiags = pp.diagnostics || [], plainRules = pp.rules || [];
    document.getElementById("templatesWrap").innerHTML = sk.templates.map((t, idx) => {
      const pt = plainTpls[idx] || plainTpls.find(x => x.match && t.title.includes(x.match));
      return `
        <div style="border:1px solid var(--border);border-radius:9px;padding:10px 12px;background:var(--bg);">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px;">
            <strong style="font-size: calc(12.5px * var(--fs));">${esc(pt ? pt.title : t.title)}</strong>
            <button class="btn btn-sm" data-copy-tpl="${idx}">复制</button>
          </div>
          ${pt ? `<div class="tpl-plain-box"><div><strong>赚什么钱：</strong>${annotateGlossary(pt.plain_goal)}</div><div><strong>公式拆解：</strong>${annotateGlossary(pt.plain_how)}</div></div>` : ""}
          <div class="code-box mono" style="padding:7px 9px;font-size: calc(12px * var(--fs));white-space:pre-wrap;">${esc(t.code)}</div>
        </div>
      `;
    }).join("");
    document.querySelectorAll("[data-copy-tpl]").forEach(btn => {
      btn.onclick = () => { navigator.clipboard?.writeText(sk.templates[Number(btn.dataset.copyTpl)].code); showToast("已复制模板代码"); };
    });
    document.getElementById("diagnosticsWrap").innerHTML = `
      <table><thead><tr><th>症状</th><th>病根</th><th>怎么修</th></tr></thead><tbody>
        ${sk.diagnostics.map((d, idx) => {
          const pd = plainDiags[idx] || d;
          return `<tr>
            <td style="font-weight:600;color:var(--rust);">${annotateGlossary(pd.symptom)}</td>
            <td style="color:var(--text-2);">${annotateGlossary(pd.cause)}</td>
            <td style="color:var(--sage);font-weight:500;">${annotateGlossary(pd.fix)}</td>
          </tr>`;
        }).join("")}
      </tbody></table>
    `;
    document.getElementById("coreRulesWrap").innerHTML = sk.rules.map((r, idx) => `<li>${annotateMarkdownText(plainRules[idx] || r)}</li>`).join("");
  }

  // Subpane 3: Full Mining Playbooks
  let activeMiningDs = (MINING_PB.datasets && MINING_PB.datasets[0]) ? MINING_PB.datasets[0].id : "";
  let frameworkExpanded = false;
  function renderMiningFramework() {
    const fw = MINING_PB.framework, body = document.getElementById("miningFrameworkBody");
    if (!fw) { body.innerHTML = `<div class="card-sub">暂无配置</div>`; return; }
    document.getElementById("miningFrameworkTitle").textContent = fw.title || "Alpha 挖掘通用 4 步法";
    if (!frameworkExpanded) { body.innerHTML = `<div class="card-sub">${esc(fw.subtitle || "")}（已折叠，点击右上角展开）</div>`; return; }
    body.innerHTML = `
      <div class="grid-4" style="margin-top:8px;">
        ${(fw.steps || []).map(s => `<div class="mining-step-card">
          <div style="display:flex;align-items:center;gap:7px;"><span class="mining-step-num">${esc(s.step)}</span><strong>${esc(s.name)}</strong></div>
          <div style="font-size: calc(12px * var(--fs));color:var(--sage);font-weight:600;">${annotateGlossary(s.goal)}</div>
          <ul style="margin:2px 0 0;padding-left:16px;font-size: calc(12px * var(--fs));color:var(--text-2);">${(s.actions||[]).map(a => `<li>${annotateGlossary(a)}</li>`).join("")}</ul>
        </div>`).join("")}
      </div>
      <div class="grid-3" style="margin-top:11px;">
        ${(fw.switch_signals || []).map(sw => `<div class="switch-box ${esc(sw.level)}">
          <strong>${esc(sw.label)}</strong><div><strong>信号：</strong>${annotateGlossary(sw.trigger)}</div><div style="color:var(--text-2);"><strong>动作：</strong>${annotateGlossary(sw.action)}</div>
        </div>`).join("")}
      </div>
    `;
  }
  function renderMining() {
    renderMiningFramework();
    const list = MINING_PB.datasets || [];
    if (!list.length) return;
    if (!MINING_DS_MAP[activeMiningDs]) activeMiningDs = list[0].id;
    const pillsWrap = document.getElementById("miningDsPills");
    pillsWrap.innerHTML = list.map(pb => {
      const tagClass = pb.outcome === "stopped" ? "pill-rust" : pb.outcome === "pending" ? "pill-amber" : "pill-sage";
      const shortTag = pb.outcome === "stopped" ? "⛔ 已关停" : pb.outcome === "pending" ? "候选待定" : "已上线";
      return `<button class="ds-pill-btn ${pb.id===activeMiningDs?"active":""}" data-pick-mining="${esc(pb.id)}">
        <span class="mono">${esc(pb.id)}</span><span class="pill ${tagClass}">${shortTag}</span><span class="card-sub">${(pb.rounds||[]).length}轮</span>
      </button>`;
    }).join("");
    pillsWrap.querySelectorAll("[data-pick-mining]").forEach(b => { b.onclick = () => { activeMiningDs = b.dataset.pickMining; renderMining(); }; });

    const pb = MINING_DS_MAP[activeMiningDs];
    const outcomePill = pb.outcome === "stopped" ? "pill-rust" : pb.outcome === "pending" ? "pill-amber" : "pill-sage";
    document.getElementById("miningDatasetDetail").innerHTML = `
      <div style="border:1px solid var(--border);border-radius:10px;padding:14px;background:var(--bg-sub);">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap;">
          <div style="flex:1;min-width:240px;">
            <div style="font-size: calc(15.5px * var(--fs));font-weight:750;">${esc(pb.title)}</div>
            <div style="font-size: calc(12.5px * var(--fs));color:var(--text-2);margin-top:4px;"><strong>结论：</strong>${annotateGlossary(pb.one_liner_plain || pb.one_liner || pb.summary || "")}</div>
          </div>
          <div style="display:flex;gap:6px;"><span class="pill ${outcomePill}">${esc(pb.outcome_label)}</span><span class="pill pill-amber">${Number(pb.multiplier||1).toFixed(1)}x</span></div>
        </div>
        ${(pb.outline && pb.outline.length) ? `<div class="outline-flow">${pb.outline.map((n,i)=>`<span class="outline-node">${esc(n)}</span>${i<pb.outline.length-1?"<span>→</span>":""}`).join("")}</div>` : ""}
        <div class="round-timeline" style="margin-top:12px;">
          ${(pb.rounds || []).map(r => {
            const tone = r.phase_tone || "slate";
            return `<div class="round-card tone-${esc(tone)}">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <strong>${esc(r.round)}</strong><span class="pill pill-${tone==="sage"?"sage":tone==="amber"?"amber":tone==="rust"?"rust":"slate"}">${esc(r.phase)}</span>
              </div>
              <div class="round-goal"><strong>① 这轮干什么：</strong>${annotateGlossary(r.goal || r.hypothesis || "")}</div>
              <div class="round-alpha-grid">
                ${(r.alphas || []).map(ref => {
                  const a = ALPHA_MAP[ref.id];
                  if (!a) return `<div class="round-alpha-chip"><strong class="mono">${esc(ref.id)}</strong> · ${esc(ref.label)}</div>`;
                  return `<div class="round-alpha-chip" data-open-alpha="${esc(a.id)}">
                    <div class="rac-head">
                      <div class="rac-label">${esc(ref.label)}</div>
                      <span class="rac-actions">${a.status==="ACTIVE"?`<span class="pill pill-sage">ACTIVE</span>`:""}<span class="mono card-sub">${esc(a.id)}</span></span>
                    </div>
                    <div class="rac-formula">${esc(ref.formula_zh || a.core_formula_zh || a.expression)}</div>
                    ${ref.tweak_zh ? `<div class="rac-tweak">微调：${esc(ref.tweak_zh)}</div>` : ""}
                    <div class="rac-metrics num">
                      <div class="rac-metric"><span class="k">Sharpe</span><span class="v ${metricTone("sharpe",a.sharpe)}">${fmtNum(a.sharpe)}</span></div>
                      <div class="rac-metric"><span class="k">Fitness</span><span class="v ${metricTone("fitness",a.fitness)}">${fmtNum(a.fitness)}</span></div>
                      <div class="rac-metric"><span class="k">TO</span><span class="v ${metricTone("turnover",a.turnover)}">${fmtPct(a.turnover,1)}</span></div>
                    </div>
                    ${renderStuckBox(ref.stuck || (a.stuck_auto && a.stuck_auto.text) || "", ref.stuck_tone || (a.stuck_auto && a.stuck_auto.tone) || "warn")}
                    ${renderRawFormulaToggle(a.expression)}
                  </div>`;
                }).join("")}
              </div>
              <div class="round-next"><strong>➡️ 下一轮怎么排查：</strong>${annotateGlossary(r.next_step || r.decision || "")}</div>
            </div>`;
          }).join("")}
        </div>
      </div>
    `;
  }
  document.getElementById("btnToggleFramework").onclick = () => { frameworkExpanded = !frameworkExpanded; renderMiningFramework(); };

  function openPlaybookForDataset(dsId) {
    if (MINING_DS_MAP[dsId]) activeMiningDs = dsId;
    switchView("toolbox");
    switchToolboxSub("playbooks");
    renderMining();
  }

  // Subpane 4: Option8/9 Queue
  let queueFilter = "all";
  function renderQueue() {
    const doneCount = DATA.queue.filter(q => q.status === "done").length;
    const nextQ = DATA.queue.find(q => q.status !== "done");
    document.getElementById("streakKpis").innerHTML = `
      <div class="card"><div class="kpi-label">美东 Streak</div><div class="kpi-val num" style="color:${M.today_et_done?"var(--sage)":"var(--amber)"};">${M.streak_days} 天</div><div class="kpi-foot">美东 ${M.today_et}：${M.today_et_done?"已打卡 ✅":"待自动模拟"}</div></div>
      <div class="card"><div class="kpi-label">option8/9 队列进度</div><div class="kpi-val num">${doneCount}/${DATA.queue.length}</div><div class="kpi-foot">每天 15:00 BJT 自动推进</div></div>
      <div class="card"><div class="kpi-label">下一条待测</div><div class="mono" style="font-weight:800;margin-top:4px;">${nextQ ? esc(nextQ.id) : "已完成"}</div><div class="kpi-foot">${nextQ ? esc(nextQ.hypothesis_zh || nextQ.hypothesis) : ""}</div></div>
    `;
    const list = DATA.queue.filter(q => queueFilter === "all" || q.status === queueFilter);
    document.getElementById("queueCardsWrap").innerHTML = list.map((q, idx) => {
      const r = q.result;
      return `<div class="card" style="padding:12px 14px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <div><strong class="mono">#${idx+1} ${esc(q.id)}</strong> <span class="pill pill-plum">${esc(q.dataset)}</span></div>
          <span class="pill ${q.status==="done"?"pill-sage":"pill-amber"}">${q.status==="done"?"已跑完":"待测"}</span>
        </div>
        <div style="font-size: calc(12.25px * var(--fs));margin-top:6px;">${annotateGlossary(q.hypothesis_zh || q.hypothesis)}</div>
        <div class="rac-formula" style="margin-top:6px;">${esc(q.core_formula_zh || q.expression)}</div>
        ${renderRawFormulaToggle(q.expression)}
        ${r ? `<div style="margin-top:7px;display:flex;justify-content:space-between;align-items:center;font-size: calc(12px * var(--fs));">
          <span class="num">Sh <strong>${fmtNum(r.sharpe)}</strong> · Fit <strong>${fmtNum(r.fitness)}</strong></span>
          <button class="btn btn-sm" data-open-alpha="${esc(r.alpha_id)}">拆解 ${esc(r.alpha_id)}</button>
        </div>` : ""}
      </div>`;
    }).join("");
  }
  document.getElementById("queueFilterChips").addEventListener("click", e => {
    const b = e.target.closest("[data-qf]"); if (!b) return;
    queueFilter = b.dataset.qf;
    document.querySelectorAll("#queueFilterChips .chip").forEach(c => c.classList.toggle("active", c.dataset.qf === queueFilter));
    renderQueue();
  });

  // =========================================================================
  // SLIDE-OVER EXPRESSION INSPECTOR DRAWER
  // =========================================================================
  let currentDrawerAlphaId = null;
  function renderSinglePnlSvg(series) {
    if (!series || series.length < 3) return `<div class="card-sub">暂无缓存净值曲线</div>`;
    const W = 540, H = 145, padL = 46, padR = 10, padT = 10, padB = 20;
    let minV = Math.min(0, ...series), maxV = Math.max(0, ...series);
    if (maxV === minV) { maxV += 1; minV -= 1; }
    const xOf = i => padL + (i / (series.length - 1)) * (W - padL - padR);
    const yOf = v => padT + (1 - (v - minV) / (maxV - minV)) * (H - padT - padB);
    const pts = series.map((v, i) => `${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
    const col = series[series.length - 1] >= 0 ? "var(--sage)" : "var(--rust)";
    const y0 = yOf(0);
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:145px;display:block;">
      <line x1="${padL}" y1="${y0.toFixed(1)}" x2="${W-padR}" y2="${y0.toFixed(1)}" stroke="var(--border-strong)" stroke-dasharray="3,3" />
      <text x="${padL-5}" y="${(padT+8).toFixed(1)}" text-anchor="end" fill="var(--text-3)" style="font-size:11px">${(maxV/1e6).toFixed(1)}M</text>
      <text x="${padL-5}" y="${(H-padB).toFixed(1)}" text-anchor="end" fill="var(--text-3)" style="font-size:11px">${(minV/1e6).toFixed(1)}M</text>
      <polyline fill="none" stroke="${col}" stroke-width="2.1" points="${pts}" />
      <text x="${padL}" y="${H-4}" fill="var(--text-3)" style="font-size:11px">2019</text>
      <text x="${W-padR}" y="${H-4}" text-anchor="end" fill="var(--text-3)" style="font-size:11px">2023</text>
    </svg>`;
  }

  function closeAlphaDrawer() {
    currentDrawerAlphaId = null;
    document.getElementById("alphaDrawer").classList.remove("open");
    document.getElementById("alphaDrawerBackdrop").classList.remove("open");
    document.getElementById("alphaDrawer").setAttribute("aria-hidden", "true");
  }
  document.getElementById("alphaDrawerBackdrop").addEventListener("click", closeAlphaDrawer);

  function openAlphaDrawer(aid) {
    const a = ALPHA_MAP[aid]; if (!a) return;
    currentDrawerAlphaId = aid;
    const n = getAlphaNote(a.id);
    const corrEntries = Object.entries(a.corrs || {}).sort((x, y) => Math.abs(y[1]) - Math.abs(x[1]));

    document.getElementById("alphaDrawerTop").innerHTML = `
      <div style="display:flex;align-items:center;gap:7px;flex-wrap:wrap;">
        <span class="mono" style="font-size: calc(17px * var(--fs));font-weight:800;">${esc(a.id)}</span>
        <span class="pill ${a.status==="ACTIVE"?"pill-sage":a.is_passing?"pill-amber":"pill-rust"}">${esc(a.status)}</span>
        ${a.grade && a.grade!=="—" ? `<span class="pill">${esc(a.grade)}</span>` : ""}
        <span class="pill pill-plum">${esc(a.dataset)}</span>
        ${a.bjt_date ? `<button class="date-badge ${a.bjt_date===M.today_bjt?"is-today":""}" id="btnDrawerJumpDay">📅 北京 ${esc(a.bjt_datetime || a.bjt_date)}</button>` : ""}
      </div>
      <div style="display:flex;gap:6px;align-items:center;">
        <button class="btn btn-sm" id="btnDrawerCopy">复制表达式</button>
        <a class="btn btn-primary btn-sm" href="${esc(a.url)}" target="_blank" rel="noopener">BRAIN 打开 ↗</a>
        <button class="btn btn-sm" id="btnDrawerClose" title="关闭 (Esc)">✕</button>
      </div>
    `;

    document.getElementById("alphaDrawerBody").innerHTML = `
      <div class="card" style="padding:13px 15px;">
        ${n.title ? `<div style="font-size: calc(14px * var(--fs));font-weight:750;margin-bottom:7px;">${esc(n.title)}</div>` : ""}
        <div style="display:flex;flex-wrap:wrap;gap:5px;margin-bottom:10px;">
          <span class="pill">${esc(a.settings.region)} / ${esc(a.settings.universe)} / d${a.settings.delay}</span>
          <span class="pill">${esc(a.settings.neutralization)}</span>
          <span class="pill">Decay ${a.settings.decay}</span>
          <span class="pill">Trunc ${a.settings.truncation}</span>
          <span class="pill">nan ${esc(a.settings.nanHandling)}</span>
          ${a.et_date ? `<span class="pill">美东 ${esc(a.et_date)} ${esc(a.et_time)}</span>` : ""}
        </div>
        <div class="grid-5">
          <div style="background:var(--bg);padding:8px 10px;border-radius:8px;border:1px solid var(--border);">
            <div class="kpi-label">Sharpe (Tr/Te)</div>
            <div style="font-size: calc(16px * var(--fs));font-weight:800;" class="num">${fmtNum(a.sharpe)}</div>
            <div class="card-sub num">${fmtNum(a.train_sharpe)}/${fmtNum(a.test_sharpe)}</div>
          </div>
          <div style="background:var(--bg);padding:8px 10px;border-radius:8px;border:1px solid var(--border);">
            <div class="kpi-label">Fitness</div>
            <div style="font-size: calc(16px * var(--fs));font-weight:800;color:${a.fitness>=1.0?"var(--sage)":"var(--rust)"};" class="num">${fmtNum(a.fitness)}</div>
            <div class="card-sub">门槛 ≥1.0</div>
          </div>
          <div style="background:var(--bg);padding:8px 10px;border-radius:8px;border:1px solid var(--border);">
            <div class="kpi-label">Ret / DD</div>
            <div style="font-size: calc(16px * var(--fs));font-weight:800;" class="num">${fmtPct(a.returns,1)}</div>
            <div class="card-sub num">DD ${fmtPct(a.drawdown,1)}</div>
          </div>
          <div style="background:var(--bg);padding:8px 10px;border-radius:8px;border:1px solid var(--border);">
            <div class="kpi-label">TO / Margin</div>
            <div style="font-size: calc(16px * var(--fs));font-weight:800;" class="num">${fmtPct(a.turnover,1)}</div>
            <div class="card-sub num">${a.margin_bps!=null?a.margin_bps+" bps":"—"}</div>
          </div>
          <div style="background:var(--bg);padding:8px 10px;border-radius:8px;border:1px solid var(--border);">
            <div class="kpi-label">4Y 最大相关</div>
            <div style="font-size: calc(16px * var(--fs));font-weight:800;color:${a.max_corr!=null&&Math.abs(a.max_corr)>=0.7?"var(--rust)":"var(--sage)"};" class="num">${a.max_corr!=null?fmtNum(a.max_corr,3):"—"}</div>
            <div class="card-sub">日收益</div>
          </div>
        </div>
        <div style="margin-top:11px;">
          <div class="kpi-label">交互式 FastExpr（悬停/点击 <span style="color:var(--plum);font-weight:700;">梅红字段</span> 或 <span style="color:var(--slate);font-weight:700;">蓝色算子</span> 查释义）</div>
          ${exprBlock(a.expression, { id: "drawerExprBox" })}
          <div class="inspector-box" id="drawerTokenInspector">💡 悬停或点击上方公式中的任意字段/算子查看释义；点击字段可打开详情记笔记。</div>
        </div>
      </div>

      <div class="card" style="padding:13px 15px;">
        <div class="card-title"><span>Step 1 → N 表达式分步拆解</span><span class="card-sub">AST 自动拆解</span></div>
        <div class="steps-flow">
          ${a.analysis.steps.map((st, idx) => `
            <div class="step-card">
              <div class="step-head"><span class="step-num">Step ${idx+1} · ${esc(st.stage)}</span><strong>${esc(st.title)}</strong></div>
              <div class="step-code mono">${esc(st.code)}</div>
              <div class="step-detail">${annotateGlossary(st.detail)}</div>
            </div>
          `).join("")}
        </div>
      </div>

      <div class="grid-2">
        <div class="card" style="padding:13px 15px;">
          <div class="card-title"><span>赚钱直觉 &amp; 个人批注</span></div>
          ${n.economics ? `<div style="margin-bottom:8px;"><span class="pill pill-sage">赚钱逻辑</span><div style="font-size: calc(12.5px * var(--fs));margin-top:3px;">${annotateGlossary(n.economics)}</div></div>` : ""}
          ${n.takeaway ? `<div style="margin-bottom:8px;"><span class="pill pill-slate">关键复盘</span><div style="font-size: calc(12.5px * var(--fs));margin-top:3px;">${annotateGlossary(n.takeaway)}</div></div>` : ""}
          ${a.auto_diags.length ? `<div style="margin-bottom:8px;"><span class="pill pill-amber">自动体检</span><ul style="margin:4px 0 0;padding-left:16px;font-size: calc(12px * var(--fs));color:var(--text-2);">${a.auto_diags.map(d=>`<li>${annotateGlossary(d)}</li>`).join("")}</ul></div>` : ""}
          <div style="border-top:1px solid var(--border);padding-top:8px;margin-top:8px;">
            <input type="text" id="drNoteTitle" value="${esc(n.title)}" placeholder="自定义中文简称..." style="width:100%;margin-bottom:6px;" />
            <textarea id="drNoteBody" placeholder="写下你的理解、迭代灵感或踩坑笔记...">${esc(n.user_note)}</textarea>
            <input type="text" id="drNoteTags" value="${esc(n.tags.join(", "))}" placeholder="标签（逗号分隔）" style="width:100%;margin-top:6px;" />
            <div style="margin-top:7px;display:flex;justify-content:flex-end;">
              <button class="btn btn-primary btn-sm" id="btnDrawerSaveNote">保存批注</button>
            </div>
          </div>
        </div>
        <div class="card" style="padding:13px 15px;">
          <div class="card-title"><span>5Y 净值曲线 &amp; ACTIVE 相关</span></div>
          ${renderSinglePnlSvg(a.pnl_series)}
          ${corrEntries.length ? `<div style="margin-top:9px;display:flex;flex-direction:column;gap:5px;">
            ${corrEntries.map(([oid, cv]) => `<div style="display:flex;align-items:center;gap:7px;font-size: calc(12px * var(--fs));">
              <span class="mono" style="width:78px;font-weight:700;">vs ${esc(oid)}</span>
              <div style="flex:1;height:7px;background:var(--bg-sub);border-radius:99px;overflow:hidden;">
                <div style="width:${Math.min(100,Math.round(Math.abs(cv)*100))}%;height:100%;background:${Math.abs(cv)>=0.7?"var(--rust)":Math.abs(cv)>=0.5?"var(--amber)":"var(--sage)"};"></div>
              </div>
              <span class="num" style="width:48px;text-align:right;font-weight:700;">${cv>=0?"+":""}${cv.toFixed(3)}</span>
            </div>`).join("")}
          </div>` : ""}
        </div>
      </div>
    `;

    document.getElementById("alphaDrawer").classList.add("open");
    document.getElementById("alphaDrawerBackdrop").classList.add("open");
    document.getElementById("alphaDrawer").setAttribute("aria-hidden", "false");

    document.getElementById("btnDrawerClose").onclick = closeAlphaDrawer;
    document.getElementById("btnDrawerCopy").onclick = () => { navigator.clipboard?.writeText(a.expression); showToast("已复制表达式"); };
    const jumpDayBtn = document.getElementById("btnDrawerJumpDay");
    if (jumpDayBtn) jumpDayBtn.onclick = () => { closeAlphaDrawer(); jumpToDailyDate(a.bjt_date); };
    document.getElementById("btnDrawerSaveNote").onclick = () => {
      const tags = document.getElementById("drNoteTags").value.split(/[,，]/).map(s => s.trim()).filter(Boolean);
      LOCAL_NOTES.alphas[a.id] = {
        title: document.getElementById("drNoteTitle").value.trim(),
        user_note: document.getElementById("drNoteBody").value.trim(),
        tags,
      };
      saveLocalNotes(LOCAL_NOTES);
      renderDailyRuns(); renderPoolView(); renderErrors();
      showToast("已保存批注：" + a.id);
    };

    const exprBox = document.getElementById("drawerExprBox");
    const insp = document.getElementById("drawerTokenInspector");
    function inspectToken(el) {
      const t = el.dataset.tokType, v = el.dataset.tokVal;
      if (t === "field" && FIELD_MAP[v]) {
        const f = FIELD_MAP[v], fn = getFieldNote(v);
        insp.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <div><strong class="mono" style="color:var(--plum);">${esc(f.id)}</strong> <span class="pill pill-slate">${esc(f.ds)}</span> <span class="pill">${esc(f.type)}</span> <span class="pill">覆盖 ${Math.round(f.cov*100)}%</span></div>
          <button class="btn btn-sm" id="btnInspField">字段详情 / 记笔记</button>
        </div><div style="margin-top:5px;color:var(--text-2);">${esc(f.desc)}</div>${f.desc_zh?`<div style="margin-top:3px;color:var(--text-1);">${esc(f.desc_zh)}</div>`:""}${fn?`<div style="margin-top:4px;color:var(--sage);font-weight:600;">📝 ${esc(fn)}</div>`:""}`;
        document.getElementById("btnInspField").onclick = () => openFieldModal(f.id);
      } else if (t === "op") {
        const doc = DATA.operators[v];
        insp.innerHTML = `<strong class="mono" style="color:var(--slate);">${esc(v)}()</strong> ` + (doc ? `<span class="pill pill-slate">${esc(doc.cat)}</span><div style="margin-top:4px;">${esc(doc.desc)}</div>` : "FastExpr 内置算子。");
      } else if (t === "group") {
        insp.innerHTML = `<strong class="mono" style="color:var(--amber);">${esc(v)}</strong> — ${esc(DATA.groups[v] || "分组字段")}`;
      }
    }
    exprBox.addEventListener("mouseover", e => { const el = e.target.closest("[data-tok-type]"); if (el) inspectToken(el); });
    exprBox.addEventListener("click", e => {
      const el = e.target.closest("[data-tok-type]");
      if (el) { inspectToken(el); if (el.dataset.tokType === "field") openFieldModal(el.dataset.tokVal); }
    });
  }

  // ===== GLOBAL DELEGATED CLICKS & ESC HANDLER =====
  document.addEventListener("click", e => {
    const t = e.target.closest(".g-term");
    if (t) {
      e.preventDefault(); e.stopImmediatePropagation();
      if (gpEl.classList.contains("open") && gpAnchor === t && gpPinned) hideGlossaryPopover();
      else showGlossaryPopover(t.dataset.termId, t, true);
      return;
    }
    if (gpEl.classList.contains("open") && !gpEl.contains(e.target)) hideGlossaryPopover();
    if (e.target.closest(".rac-raw-toggle")) return;

    const jd = e.target.closest("[data-jump-date]");
    if (jd) { e.stopPropagation(); jumpToDailyDate(jd.dataset.jumpDate); return; }

    const pb = e.target.closest("[data-open-playbook]");
    if (pb) { e.stopPropagation(); openPlaybookForDataset(pb.dataset.openPlaybook); return; }

    const aEl = e.target.closest("[data-open-alpha]");
    if (aEl && !e.target.closest("a")) { openAlphaDrawer(aEl.dataset.openAlpha); return; }

    const fEl = e.target.closest("[data-open-field]");
    if (fEl) { openFieldModal(fEl.dataset.openField); return; }
  });

  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    if (gpEl.classList.contains("open")) { hideGlossaryPopover(); return; }
    const openModal = document.querySelector(".modal-backdrop.open");
    if (openModal) { openModal.classList.remove("open"); return; }
    if (currentDrawerAlphaId) { closeAlphaDrawer(); return; }
  });

  // Initial Render
  renderDailyView();
  renderPoolView();
  renderPortfolio();
  renderDatasets();
  renderFieldTable();
  renderErrors();
  renderTemplatesAndRules();
  renderMining();
  renderQueue();
})();
</script>
</body>
</html>
"""


def build_html(output_path: Path) -> Path:
    payload = build_payload()
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    # Escape closing script tags safely inside embedded JSON
    payload_json = payload_json.replace("</", "<\\/")
    html = HTML_TEMPLATE.replace("__PAYLOAD_JSON__", payload_json)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_suffix(".tmp.html")
    tmp.write_text(html, encoding="utf-8")
    tmp.replace(output_path)
    return output_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build the standalone offline WorldQuant BRAIN Alpha Research Dashboard HTML."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output HTML path (default: {DEFAULT_OUTPUT}).",
    )
    parser.add_argument(
        "--merge-notes",
        type=Path,
        default=None,
        help="Optional exported browser notes JSON to merge into config/alpha_notes.json before building.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Build the dashboard using bundled synthetic demo data (examples/demo_alpha_db.json).",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open the generated dashboard in the default system browser.",
    )
    return parser.parse_args()


def main() -> int:
    global ALPHA_DB_PATH, NOTES_PATH
    args = parse_args()
    if args.demo:
        ALPHA_DB_PATH = PROJECT_ROOT / "examples" / "demo_alpha_db.json"
        NOTES_PATH = PROJECT_ROOT / "examples" / "demo_alpha_notes.json"
    if args.merge_notes is not None:
        merge_exported_notes(NOTES_PATH, args.merge_notes)
    out = build_html(args.output)
    size_kb = out.stat().st_size / 1024
    print(f"Dashboard built: {out} ({size_kb:.1f} KB)")
    if args.open:
        webbrowser.open(out.resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
