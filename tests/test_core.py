import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from wqlib import core  # noqa: E402

RULES = core.load_rules()
OK = {"LOW_SHARPE": ["PASS", 2, 1.25], "SELF_CORRELATION": ["PENDING", None, None]}
DATES = [f"{y}-{m:02d}-{d:02d}" for y in range(2019, 2024) for m in range(1, 13) for d in range(1, 21)]


def make_db(specs):
    """specs: id -> (returns, overrides)"""
    db = {"alphas": {}, "calendars": {}}
    for aid, (r, extra) in specs.items():
        dates = extra.pop("dates", DATES)
        a = {"status": "UNSUBMITTED", "grade": "GOOD", "sharpe": 2.0, "test_sharpe": 1.5, "checks": dict(OK),
             "settings": {"region": "USA", "delay": 1}, "expression": f"rank(f_{aid})", **extra}
        core.attach_pnl(db, a, list(zip(dates, np.cumsum(r).tolist())))
        db["alphas"][aid] = a
    return db


class Correlation(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(0)
        self.x = self.rng.normal(0.05, 1, len(DATES))

    def test_aligns_by_date_not_by_position(self):
        # Same signal, but one history stops a month early: tail alignment would give ~0.
        db = make_db({"A": (self.x, {}), "B": (self.x[:-20], {"dates": DATES[:-20]})})
        self.assertGreater(core.Returns(db).corr("A", "B"), 0.99)
        self.assertLess(abs(np.corrcoef(np.diff(np.cumsum(self.x))[-900:], np.diff(np.cumsum(self.x[:-20]))[-900:])[0, 1]), 0.2)

    def test_missing_pnl_is_unknown_not_zero(self):
        db = make_db({"A": (self.x, {}), "B": (self.x, {"status": "ACTIVE"})})
        db["alphas"]["A"]["pnl"] = []
        ret = core.Returns(db)
        self.assertIsNone(ret.corr("A", "B"))
        self.assertEqual(core.corr_state("A", db, ret, RULES)[0], "unknown")

    def test_legacy_records_without_calendar(self):
        db = make_db({"A": (self.x, {}), "B": (self.x, {}), "C": (self.x[:-20], {"dates": DATES[:-20]})})
        for a in db["alphas"].values():
            a.pop("cal")
        ret = core.Returns(db)
        self.assertGreater(ret.corr("A", "B"), 0.99)
        self.assertIsNone(ret.corr("A", "C"))


class StockpileAndGate(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(1)
        n = len(DATES)
        s1, s2, s3 = (rng.normal(0.1, 1, n) for _ in range(3))
        near = lambda s: s + rng.normal(0, 0.2, n)  # noqa: E731
        self.db = make_db({
            "ACT": (s1, {"status": "ACTIVE", "sharpe": 1.75}),
            "EXEMPT": (near(s1), {"sharpe": 2.2}),
            "LOCKED": (near(s1), {"sharpe": 1.8}),
            "MAIN": (s2, {"sharpe": 2.4}),
            "BACKUP": (near(s2), {"sharpe": 2.1}),
            "BROKEN": (s3, {"sharpe": 2.4, "checks": {**OK, "LOW_SUB_UNIVERSE_SHARPE": ["FAIL", 1.0, 1.03]}}),
            "AVG": (near(s2), {"grade": "AVERAGE", "sharpe": 1.5}),
        })
        self.ret = core.Returns(self.db)
        self.stock = core.build_stockpile(self.db, self.ret, RULES)

    def test_counts_signals_not_variants(self):
        self.assertEqual(self.stock.raw_count, 5)
        self.assertEqual(sorted(self.stock.mains), ["EXEMPT", "MAIN"])
        self.assertEqual(self.stock.rejected, {"locked": ["LOCKED"], "check_fail": ["BROKEN"]})
        self.assertEqual(next(c for c in self.stock.clusters if c.main == "MAIN").backups, ["BACKUP"])

    def test_delay_does_not_separate_correlation_pools(self):
        self.db["alphas"]["LOCKED"]["settings"] = {"region": "USA", "delay": 0}
        self.assertEqual(core.corr_state("LOCKED", self.db, self.ret, RULES)[0], "locked")
        self.db["alphas"]["LOCKED"]["settings"] = {"region": "EUR", "delay": 1}
        self.assertEqual(core.corr_state("LOCKED", self.db, self.ret, RULES)[0], "clean")

    def verdict(self, aid):
        return core.gate(aid, self.db, self.ret, RULES, self.stock)

    def test_gate(self):
        self.assertTrue(self.verdict("MAIN").ok, self.verdict("MAIN"))
        self.assertTrue(self.verdict("EXEMPT").ok)
        self.assertTrue(any("例外" in w for w in self.verdict("EXEMPT").warns))
        self.assertIn("LOW_SUB_UNIVERSE_SHARPE", " ".join(self.verdict("BROKEN").blocks))
        self.assertFalse(self.verdict("LOCKED").ok)
        self.assertIn("备选", " ".join(self.verdict("BACKUP").blocks))

    def test_average_that_would_lock_ammo_is_blocked(self):
        text = " ".join(self.verdict("AVG").blocks)
        self.assertIn("更强弹药", text)
        self.assertIn("等级", text)

    def test_weak_last_year_is_blocked(self):
        self.db["alphas"]["MAIN"]["test_sharpe"] = 0.08
        self.assertIn("最近一年", " ".join(self.verdict("MAIN").blocks))


class Expressions(unittest.TestCase):
    def test_flat_expr_keeps_the_signal(self):
        e = "/* note */\nc = ts_backfill(cash_st, 120);\n// why\ngroup_rank(c / cap, industry)"
        self.assertEqual(core.flat_expr(e), "c = ts_backfill(cash_st, 120); group_rank(c / cap, industry)")

    def test_family_key_masks_parameters_but_not_field_names(self):
        a = core.family_key("ts_rank(implied_volatility_call_60, 20) * 0.5")
        b = core.family_key("ts_rank(implied_volatility_call_60, 63) * 1.5")
        c = core.family_key("ts_rank(implied_volatility_call_90, 20) * 0.5")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_dataset_lookup_uses_catalog(self):
        self.assertEqual(core.datasets_of("rank(operating_income / equity)"), ["fundamental6"])


class Storage(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "db.json"
            db = make_db({"A": (np.ones(len(DATES)), {})})
            core.save_db(db, p)
            self.assertEqual(core.load_db(p)["alphas"], json.loads(json.dumps(db["alphas"])))
            self.assertEqual([x.name for x in Path(d).iterdir()], ["db.json"])


if __name__ == "__main__":
    unittest.main()
