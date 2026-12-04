"""Run with python -m unittest backtest.test_release from the repository root."""
from contextlib import closing
import unittest

import pandas as pd

from .factors import compute_panels, verify_panels
from .fast_backtest import Research, Rules
from .frozen import DATA, NAMES, open_database, summarize_ledgers


class HistoricalLedgerTests(unittest.TestCase):
    def test_eight_archived_totals(self):
        snapshot = summarize_ledgers(DATA / "research-public.sqlite", NAMES)
        self.assertEqual(snapshot["dataset_kind"], "historical_outputs")
        expected = {
            "cash": (1689694.30, 1388),
            "momentum": (2027725.81, 2386),
            "strict": (1745008.86, 1498),
            "etf": (1971965.48, 2123),
            "confirmed-momentum": (1789164.58, 1528),
            "disclosed": (1705210.57, 1624),
            "matched-momentum": (1906698.97, 1874),
            "matched-strict": (1722925.12, 1466),
        }
        self.assertEqual(len(snapshot["results"]), len(expected))
        for row in snapshot["results"]:
            amount, fills = expected[row["preset"]]
            self.assertAlmostEqual(row["final_yuan"], amount, places=2)
            self.assertEqual(row["fills"], fills)
            self.assertEqual(row["sessions"], 1012)

    def test_simulation_requires_execution_data(self):
        with self.assertRaisesRegex(ValueError, "historical outputs"):
            Research(DATA / "research-public.sqlite")


class SyntheticReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.study = Research(DATA / "demo.sqlite")

    def test_all_accounts(self):
        self.assertEqual(self.study.kind, "synthetic_demo")
        for key, result in self.study.compare(NAMES).items():
            with self.subTest(preset=key):
                self.assertLessEqual(self.study.verify(key, result[0]), 0.0001)
                self.assertGreater(len(result[1]), 0)
                self.assertGreaterEqual(result[0].现金元.min(), -0.01)

    def test_factors(self):
        with closing(open_database(self.study.path)) as conn:
            factors = compute_panels(conn)
            self.assertGreater(factors.mom.count(), 0)
            verify_panels(conn, factors)

    def test_cutoff_prefix(self):
        days = self.study.market[0]
        cutoff = days[len(days) // 2]
        rules = Rules(enter=75, exit=60, max_names=3, per_theme=1)
        full = self.study.compare(["momentum"], rules)["momentum"]
        prefix = Research(self.study.path, cutoff).compare(["momentum"], rules)["momentum"]
        for dataset, short in zip(full[:2], prefix[:2]):
            expected = dataset[dataset.日期 <= cutoff].reset_index(drop=True)
            pd.testing.assert_frame_equal(short, expected, check_exact=True)


if __name__ == "__main__":
    unittest.main()
