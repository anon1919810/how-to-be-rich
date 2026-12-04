import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from strategy_board import board


class StrategyBoardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        clock = patch("strategy_board.datetime", wraps=datetime)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.clock.now.return_value = datetime.fromisoformat("2026-12-04T08:10:00+08:00")
        self.folder = self.root / "outputs" / "主策略模拟盘"
        self.quotes = self.root / "outputs" / "策略看盘" / "quotes.json"
        self.selection = self.folder / "采集" / "2026-11-30" / "四因子选股.json"
        self.one = "000001.SZ"
        self.two = "000002.SZ"
        self.period = "2026-11-30"
        self.days = ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
        self.write(self.folder / "采集" / "日历" / "2026-12-04.json",
                   [dict(calendar_date=d, is_trading_day="1") for d in self.days])
        weights = {self.one: .5, self.two: .25}
        self.write(self.selection, dict(period=self.period, weights={"组合": weights},
                   names={self.one: "一号", self.two: "二号"}, selected={"通信": [self.one, self.two]}))
        self.write(self.folder / "账户登记.json", {"account_id": "a"})
        self.report = dict(account_id="a", strategy="组合", status="已启用，待首次结算",
                           first_session="2026-12-03", effective_date="2026-12-03", positions={},
                           settled_sessions=0, last_valuation=None, initial_cents=10000, equity_cents=10000,
                           cash_cents=10000, signal_day="2026-12-02", signal={"scale": .5},
                           plan=dict(period=self.period, valid_from="2026-12-03", normal_weights=weights,
                                     selection_sha256=hashlib.sha256(self.selection.read_bytes()).hexdigest()))
        q = dict(day="2026-12-02", previous_day="2026-12-01", close=11, prev_close=10, source="测试源")
        self.feed = dict(day=q["day"], previous_day=q["previous_day"], quotes={
            self.one: q.copy(), self.two: dict(q, close=8)},
            benchmarks={"通信": dict(q, close=10.5, name="通信指数", code="801730", proxy=False)})
        with closing(sqlite3.connect(self.folder / "账本.sqlite")) as db:
            db.executescript("create table accounts(book text, principal real);"
                             "insert into accounts values ('组合',100);"
                             "create table ledger(day text,kind text,body text);")

    @staticmethod
    def write(path, payload):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf8")

    def view(self):
        self.write(self.folder / "latest.json", self.report)
        self.write(self.quotes, self.feed)
        return board(self.root)

    def settle(self, day, nav, count):
        with closing(sqlite3.connect(self.folder / "账本.sqlite")) as db:
            db.execute("insert into ledger values(?, '交易日结算', ?)",
                       (day, json.dumps({"books": {"组合": {"nav": nav}}})))
            db.commit()
        self.report.update(last_valuation=day, settled_sessions=count, status="已结算", equity_cents=round(nav * 100))

    def test_group_reference_and_real_prestart(self):
        data = self.view()
        self.assertEqual([r["name"] for r in data["members"]], ["一号", "二号"])
        self.assertAlmostEqual(data["plan"]["target_weight"], .375)
        self.assertAlmostEqual(data["plan"]["cash_weight"], .625)
        self.assertAlmostEqual(data["plan"]["day_return"], 0.)
        self.assertAlmostEqual(data["groups"][0]["day_return"], 0.)
        self.assertAlmostEqual(data["groups"][0]["excess_return"], -.05)
        self.assertIsNone(data["account"]["day_return"])
        self.assertIsNone(data["account"]["total_return"])
        self.assertTrue(any("早于" in w for w in data["warnings"]))

    def test_missing_quote_suppresses_complete_basket(self):
        self.feed["quotes"][self.two]["day"] = "2026-12-01"
        data = self.view()
        self.assertIsNone(data["members"][1]["day_return"])
        self.assertEqual(data["coverage"]["available"], 1)
        self.assertIsNone(data["groups"][0]["day_return"])
        self.assertIsNone(data["plan"]["day_return"])
        self.assertAlmostEqual(data["plan"]["target_weight"], .375)

    def test_plan_proof_failure_leaves_explicit_unknown_industry(self):
        self.selection.write_text("{}", encoding="utf8")
        data = self.view()
        self.assertEqual(data["members"][0]["industry"], "行业待核验")
        self.assertTrue(any("摘要" in w for w in data["warnings"]))

    def test_overlap_satellite_and_actual_only(self):
        self.report["satellite"] = dict(selected={self.one: "光模块"},
                                        target_weights={self.one: .025}, status="已登记")
        self.report["positions"] = {self.one: 30, "000099.SZ": 2}
        data = self.view()
        self.assertEqual(len(data["members"]), 3)
        a, _, old = data["members"]
        self.assertEqual(a["roles"], ["核心", "卫星", "持仓"])
        self.assertAlmostEqual(a["target_weight"], .275)
        self.assertAlmostEqual(a["actual_weight"], .3)
        self.assertEqual(old["roles"], ["持仓"])
        self.assertEqual(old["target_weight"], 0.)
        self.assertIsNone(old["day_return"])
        self.assertAlmostEqual(data["plan"]["day_return"], .0025)
        self.assertAlmostEqual(data["groups"][1]["target_weight"], .025)

    def test_nav_from_first_principal_and_next_prior_ledger_not_quotes(self):
        self.settle("2026-12-03", 102, 1)
        data = self.view()
        self.assertAlmostEqual(data["account"]["day_return"], .02)
        self.settle("2026-12-04", 101, 2)
        data = self.view()
        self.assertAlmostEqual(data["account"]["day_return"], 101 / 102 - 1)
        self.assertAlmostEqual(data["account"]["total_return"], .01)
        self.assertEqual(data["account"]["previous_date"], "2026-12-03")

    def test_gap_in_ledger_and_benchmark_previous_date(self):
        self.report["first_session"] = "2026-12-01"
        self.settle("2026-12-01", 101, 1)
        self.settle("2026-12-03", 99, 2)
        self.feed["benchmarks"]["通信"]["previous_day"] = "2026-11-30"
        data = self.view()
        self.assertIsNone(data["account"]["day_return"])
        self.assertAlmostEqual(data["account"]["total_return"], -.01)
        self.assertIsNone(data["groups"][0]["excess_return"])
        self.assertIsNone(data["benchmarks"][0]["day_return"])
        self.assertEqual(data["coverage"]["benchmarks_available"], 0)

    def test_feed_pair_must_be_consecutive(self):
        self.feed["previous_day"] = "2026-11-30"
        for q in self.feed["quotes"].values():
            q["previous_day"] = self.feed["previous_day"]
        data = self.view()
        self.assertEqual(data["coverage"]["available"], 0)
        self.assertIsNone(data["plan"]["day_return"])

    def test_missing_calendar_suppresses_quotes(self):
        (self.folder / "采集" / "日历" / "2026-12-04.json").unlink()
        self.assertEqual(self.view()["coverage"]["available"], 0)

    def test_same_day_before_publisher_cutoff_is_not_completed(self):
        self.clock.now.return_value = datetime.fromisoformat("2026-12-02T15:30:00+08:00")
        self.assertEqual(self.view()["coverage"]["available"], 0)
        self.clock.now.return_value = datetime.fromisoformat("2026-12-02T16:00:00+08:00")
        self.assertEqual(self.view()["coverage"]["available"], 2)

    def test_ex_date_uses_reference_price(self):
        self.feed["quotes"][self.one].update(close=9, prev_close=9, prior_session_close=10,
                                           return_basis="行情当日前收参考价")
        row = self.view()["members"][0]
        self.assertEqual(row["day_return"], 0)
        self.assertEqual(row["prior_session_close"], 10)
        self.assertEqual(row["return_basis"], "行情当日前收参考价")


if __name__ == "__main__":
    unittest.main()
