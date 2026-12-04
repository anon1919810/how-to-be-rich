from argparse import Namespace
from contextlib import nullcontext
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

BOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOARD))
from collect import collect, trading_pair
from configure_plugin import configure
from providers import INDICES, benchmark, exchange_symbol, prices, tencent
from snapshot import snapshot


class CollectionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.examples = BOARD / "examples"
        self.args = Namespace(output=self.root / "board", watchlist=self.examples / "watchlist.csv",
                              quotes=self.examples / "quotes.csv", calendar=self.examples / "calendar.csv",
                              online=False, day="2025-02-19")
        self.now = datetime.fromisoformat("2025-02-19T16:00:00+08:00")

    def test_csv_to_view_and_plugin(self):
        _, feed = collect(self.args, self.now)
        data = snapshot(self.args.output)
        self.assertEqual(data["dataset_mode"], "watchlist")
        self.assertEqual(data["coverage"]["available"], 2)
        self.assertAlmostEqual(data["plan"]["day_return"], 0.0075)
        self.assertIsNone(data["account"]["day_return"])
        self.assertIsNone(data["members"][0]["actual_weight"])
        self.assertFalse(feed["warnings"])
        market = configure(self.root / "plugin-marketplace", project=self.args.output)
        self.assertTrue((market / "plugin/runtime/settings.json").is_file())

    def test_wrong_previous_or_missing_row_suppresses_plan(self):
        path = self.root / "broken.csv"
        lines = self.args.quotes.read_text(encoding="utf8").splitlines()
        path.write_text(lines[0] + "\n" + lines[1].replace("2025-02-18", "2025-02-17") + "\n",
                        encoding="utf8")
        self.args.quotes = path
        collect(self.args, self.now)
        data = snapshot(self.args.output)
        self.assertEqual(data["coverage"]["available"], 0)
        self.assertIsNone(data["plan"]["day_return"])
        self.assertEqual(len(data["members"]), 2)

    def test_reject_incomplete_calendar_or_unfinished_session(self):
        rows = [{"date": f"2025-02-{day}", "is_trading_day": "1"} for day in (17, 18, 19)]
        with self.assertRaisesRegex(ValueError, "逐自然日"):
            trading_pair([rows[0], rows[2]], None, self.now)
        with self.assertRaisesRegex(ValueError, "未收盘"):
            trading_pair(rows, "2025-02-19", self.now.replace(hour=15))

    def test_same_session_cache_and_failure_after_date_changes(self):
        path = self.root / "watch.csv"
        path.write_text("code,name,kind,industry,target_weight\n600000.SH,示例,ETF,样本,0.5\n", encoding="utf8")
        self.args.watchlist = path
        self.args.quotes = None
        self.args.online = True
        value = prices("2025-02-18", "2025-02-19", 11, 10, "虚构测试源")
        with patch("collect.baostock_session", return_value=nullcontext(None)), patch(
                "collect.tencent", side_effect=[value, OSError("offline"), OSError("offline")]):
            collect(self.args, self.now)
            _, cached = collect(self.args, self.now)
            self.assertEqual(cached["quotes"]["600000.SH"]["close"], 11)
            self.assertTrue(any("保留" in w for w in cached["warnings"]))
            self.args.day = "2025-02-18"
            _, missing = collect(self.args, self.now)
            self.assertIn("error", missing["quotes"]["600000.SH"])

    def test_official_index_requires_exact_dates_and_publisher_return(self):
        prev, day = "2025-02-18", "2025-02-19"
        rows = [dict(indexCode="931723", tradeDate=d, close=c, changePct=p)
                for d, c, p in [("20250218",100,0), ("20250219",101,1)]]
        with patch("providers.http_json", return_value={"data": rows}):
            self.assertAlmostEqual(benchmark(INDICES["光模块"], prev, day)["change"], 0.01)
            rows[1]["changePct"] = 2
            with self.assertRaisesRegex(ValueError, "涨跌幅"):
                benchmark(INDICES["光模块"], prev, day)
            rows.pop()
            with self.assertRaisesRegex(ValueError, "相邻"):
                benchmark(INDICES["光模块"], prev, day)

    def test_tencent_validates_current_snapshot_and_ex_date_reference(self):
        self.assertEqual(exchange_symbol("510300.SH"), exchange_symbol("sh510300"))
        previous, day = "2025-02-18", "2025-02-19"
        snap = [""] * 31
        snap[2:5] = ["510300", "9", "9"]
        snap[30] = "20250219150100"
        bars = [[previous, 0, 10, 0, 0, 1], [day, 0, 9, 0, 0, 1]]
        packet = {"code": 0, "data": {"sh510300": {"day": bars, "qt": {"sh510300": snap}}}}
        with patch("providers.http_json", return_value=packet):
            row = tencent("510300.SH", previous, day)
            self.assertEqual((row["change"], row["prior_session_close"]), (0, 10))
            snap[30] = "20250220150100"
            with self.assertRaisesRegex(ValueError, "不匹配"):
                tencent("510300.SH", previous, day)
