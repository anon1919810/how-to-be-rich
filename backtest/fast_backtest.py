"""Replay satellite strategies using only the sealed local SQLite research library."""
import argparse
from contextlib import closing
from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd

from .account import simulate
from .frozen import DATA, NAMES, dataset_kind, open_database

DB = DATA / "demo.sqlite"
PRICE_COLUMNS = ["ao", "ac", "buy", "sell"]


@dataclass(frozen=True)
class Rules:
    enter: float = 70
    exit: float = 55
    exit_weeks: int = 2
    max_names: int = 5
    per_theme: int = 2
    min_entry_lot: bool = False
    weights: tuple[float, ...] | None = None

    def check(self):
        if not 0 <= self.exit <= self.enter <= 100:
            raise ValueError("Thresholds must satisfy 0 <= exit <= enter <= 100")
        if not 1 <= self.max_names <= 5 or not 1 <= self.per_theme <= self.max_names:
            raise ValueError("Require 1 <= per-theme <= max-names <= 5 under the 15% satellite budget")
        if self.weights is not None:
            if len(self.weights) != 5 or not all(np.isfinite(w) and w >= 0 for w in self.weights) or not np.isclose(sum(self.weights), 1, rtol=0, atol=1e-10):
                raise ValueError("Five finite nonnegative factor weights must sum to 1")
        if self.exit_weeks < 1:
            raise ValueError("exit-weeks must be positive")


class Research:
    """One DB read can serve an arbitrary sequence of parameter sets in memory."""

    def __init__(self, db=DB, through=None):
        self.path = Path(db).resolve()
        with closing(open_database(self.path)) as conn:
            self.kind = dataset_kind(conn)
            status = conn.execute("SELECT value FROM metadata WHERE key='evidence_values'").fetchone()
            self.complete_evidence = not status or status[0] != "withheld"
            if self.kind == "historical_outputs":
                raise ValueError(
                    "Use python -m backtest.frozen for historical outputs. For simulation, select data/demo.sqlite or a hydrated input database.")
            sessions = [d for d, in conn.execute("SELECT day FROM sessions ORDER BY day")]
            if len(sessions) < 2:
                raise ValueError("At least two trading sessions are required")
            if through and not sessions[1] <= through <= sessions[-1]:
                raise ValueError(f"through must be between {sessions[1]} and {sessions[-1]}")
            days = [d for d in sessions if through is None or d <= through]
            last = days[-1]
            self.basic = pd.read_sql_query(
                "SELECT symbol,delist_date FROM instruments ORDER BY symbol", conn).set_index("symbol")
            syms = self.basic.index
            price = pd.read_sql_query("SELECT day,symbol,ao,ac,buy,sell,open FROM bars WHERE day BETWEEN ? AND ? ORDER BY day,symbol",
                                      conn, params=(days[0], last)).set_index(["day", "symbol"])
            arrays = {}
            for key in [*PRICE_COLUMNS, "open"]:
                panel = price[key].unstack().reindex(index=days, columns=syms)
                arrays[key] = panel.eq(1).to_numpy(bool) if key in ("buy", "sell") else panel.to_numpy(float)
            self.minimum = arrays.pop("open") * np.where(syms.str.startswith("688"), 200, 100)
            self.mapping = dict(conn.execute("SELECT theme,symbol FROM etf_mapping ORDER BY rowid"))
            targets = {}
            for d, s, w in conn.execute("SELECT day,symbol,weight FROM core_target WHERE day<=? ORDER BY day,rowid", (last,)):
                targets.setdefault(d, {})[s] = w
            reg = pd.read_sql_query("SELECT day,普跌减半 FROM regime WHERE day BETWEEN ? AND ? ORDER BY day",
                                    conn, params=(days[0], last)).set_index("day")["普跌减半"]
            if list(reg.index) != days:
                raise ValueError("Missing regime day")
            self.market = days, syms, arrays, targets, reg, "research"
            self.scores = pd.read_sql_query(
                "SELECT * FROM weekly_factor WHERE day<=? ORDER BY panel,day,symbol", conn, params=(last,))
            self.weeks = list(self.scores.loc[self.scores.panel.eq("strict"), "day"].unique())
            self.hard = {}
            for symbol, publication in conn.execute("SELECT symbol,published FROM hard_exits WHERE published<?", (last,)):
                i = np.searchsorted(days, publication, side="right")
                if i < len(days):
                    self.hard.setdefault(days[i], set()).add(symbol)
            self.positive = {}
            for s, p in conn.execute("SELECT symbol,published FROM evidence WHERE published<? AND metric IN ('order_yoy','share_delta') AND value>0 ORDER BY published", (last,)):
                self.positive.setdefault(s, []).append(p)

    def rank_weeks(self, preset, rules):
        require = preset != "momentum"
        key = "full" if preset in ("strict", "disclosed") else "mom"
        panel = "disclosed" if preset == "disclosed" else "strict"
        data = self.scores[self.scores.panel.eq(panel)].copy()
        if key == "full" and rules.weights is not None:
            wm, wo, ws, wl, wr = rules.weights
            orders = (50 + data.order_yoy).clip(0, 100).fillna(50)
            changes = (50 + 25 * data.share_delta).clip(0, 100).fillna(50)
            r = data.share_rank
            levels = np.select([r.eq(1), r.le(3), r.le(5), r.notna()], [100, 80, 60, 40], default=50)
            data["full"] = wm*data.mom + wo*orders + ws*changes + wl*levels + wr*data.risk
        if key == "mom":
            order, descending = ["day", "mom", "symbol"], [True, False, True]
        else:
            order, descending = ["day", "full", "mom", "symbol"], [True, False, False, True]
        data = data.sort_values(order, ascending=descending)
        weeks = []
        for day, group in data.groupby("day", sort=True):
            current = {}
            for sym, theme, score, trend, known, confirmed in group[["symbol", "theme", key, "trend", "known", "confirmed"]].itertuples(index=False, name=None):
                current[sym] = theme, score, trend, known, confirmed
            weeks.append((day, current))
        return weeks, require

    def schedule(self, ranked, require, rules, actual=None):
        held, lows, trends, plan = {}, {}, {}, {}
        active_stops = {}
        stop_days = iter(sorted(self.hard)) if require else iter([])
        stop = next(stop_days, None)
        for day, current in ranked:
            while stop is not None and stop <= day:
                for sym in self.hard[stop]:
                    active_stops[sym] = stop
                stop = next(stop_days, None)
            keep = {}
            for sym, theme in held.items():
                if sym not in current or (actual is not None and actual.at[day, sym] <= 1e-12):
                    continue
                g, score, trend, known, _ = current[sym]
                lows[sym] = 0 if score >= rules.exit else lows.get(sym, 0)+1
                trends[sym] = 0 if trend else trends.get(sym, 0)+1
                if lows[sym] < rules.exit_weeks and trends[sym] < rules.exit_weeks and g == theme and (not require or known):
                    keep[sym] = theme
            for sym, (g, score, trend, _, confirmed) in current.items():
                if len(keep) >= rules.max_names:
                    break
                if sym in keep or not score >= rules.enter or not trend or (require and not confirmed):
                    continue
                if sum(other == g for other in keep.values()) >= rules.per_theme:
                    continue
                keep[sym] = g
                lows[sym] = trends[sym] = 0
            held = keep.copy()
            # A post-exit positive announcement first restores eligibility after its publication date.
            for sym, stopped in active_stops.items():
                if not any(stopped <= published < day for published in self.positive.get(sym, ())):
                    keep.pop(sym, None)
            plan[day] = keep
        return plan

    def compare(self, presets, rules=Rules()):
        rules.check()
        if rules.weights is not None and not self.complete_evidence:
            raise ValueError("Custom weights require underlying disclosure values")
        books = {}
        for preset in presets:
            if preset not in NAMES:
                raise ValueError(f"Unknown preset {preset}")
            self._run(preset, rules, books)
        return {k: books[k] for k in presets}

    def _run(self, preset, rules, books):
        if preset in books:
            return
        name = NAMES[preset]
        if preset in ("cash", "etf"):
            books[preset] = simulate(name, self.market, {} if preset == "cash" else dict.fromkeys(self.weeks, {}),
                                     self.mapping, self.basic, fixed=preset == "etf")
        elif preset.startswith("matched-"):
            source = preset.removeprefix("matched-")
            self._run(source, rules, books)
            books[preset] = simulate(name, self.market, {}, self.mapping, self.basic, match=books[source][2])
        else:
            ranked, require = self.rank_weeks(preset, rules)
            plan = self.schedule(ranked, require, rules)
            for _ in range(len(plan)+1):
                result = simulate(name, self.market, plan, self.mapping, self.basic,
                                  hard_exits=self.hard if require else {},
                                  entry_minimum=self.minimum if rules.min_entry_lot else None)
                observed = self.schedule(ranked, require, rules, result[4])
                if observed == plan:
                    books[preset] = result
                    break
                plan = observed
            else:
                raise ValueError("Executed prior holdings failed to converge")

    def verify(self, target, daily):
        with closing(open_database(self.path)) as conn:
            ref = pd.read_sql_query("SELECT * FROM reference_nav WHERE 组合=? AND 日期<=? ORDER BY 日期", conn,
                                    params=(NAMES[target], self.market[0][-1]))
        if ref.日期.tolist() != daily.日期.tolist():
            raise ValueError("Frozen dates differ")
        keys = ["净值元", "现金元", "卫星市值元", "当日费用元"]
        error = (daily[keys].to_numpy()-ref[keys].to_numpy())
        np.testing.assert_allclose(error, 0, atol=.0001, rtol=0, err_msg=target)
        return float(np.abs(error).max())


def summary(preset, result):
    daily, trades = result[:2]
    path = daily.净值元.to_numpy()
    years = (date.fromisoformat(daily.日期.iloc[-1])-date.fromisoformat(daily.日期.iloc[0])).days / 365.25
    return {"preset": preset, "name": NAMES[preset], "start": daily.日期.iloc[0], "end": daily.日期.iloc[-1],
            "sessions": len(daily)-1, "final_yuan": path[-1], "total_return": path[-1]/path[0]-1,
            "annual_return": (path[-1]/path[0])**(1/years)-1, "max_drawdown": float((1-path/np.maximum.accumulate(path)).max()),
            "mean_satellite_weight": float((daily.卫星市值元/daily.净值元).iloc[1:].mean()),
            "fees_yuan": float(daily.当日费用元.sum()), "fills": len(trades)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=DB)
    p.add_argument("--preset", nargs="+", choices=NAMES, default=["cash", "momentum", "strict", "etf"])
    p.add_argument("--enter", type=float, default=70)
    p.add_argument("--exit", type=float, default=55)
    p.add_argument("--exit-weeks", type=int, default=2)
    p.add_argument("--max-names", type=int, default=5)
    p.add_argument("--per-theme", type=int, default=2)
    p.add_argument("--min-entry-lot", action="store_true",
                   help="Require a new stock position to fund one exchange-minimum order")
    p.add_argument("--weights", nargs=5, type=float, metavar=("MOM", "ORDER", "SHARE_DELTA", "RANK", "RISK"),
                   help="Composite weights for strict/disclosed (including matched-strict), sum to 1")
    p.add_argument("--through", help="Last available close on/before YYYY-MM-DD within the data vintage")
    p.add_argument("--verify-frozen", action="store_true",
                   help="Compare each daily ledger with the original frozen reference")
    p.add_argument("--json", action="store_true", help="Print machine-readable results")
    p.add_argument("--export", type=Path,
                   help="Write fresh directory containing daily NAV, fills and parameters")
    args = p.parse_args()
    rules = Rules(args.enter, args.exit, args.exit_weeks, args.max_names, args.per_theme, args.min_entry_lot,
                  tuple(args.weights) if args.weights else None)
    if args.verify_frozen and rules != Rules():
        p.error("--verify-frozen requires the original parameters")
    if args.through:
        try:
            args.through = date.fromisoformat(args.through).isoformat()
        except ValueError:
            p.error("--through must be a date")
    if args.export and args.export.exists():
        p.error("--export requires a new directory")
    start = time.perf_counter()
    db = Research(args.db, args.through)
    loaded = time.perf_counter()
    books = db.compare(args.preset, rules)
    finished = time.perf_counter()
    rows = []
    for preset, book in books.items():
        row = summary(preset, book)
        if args.verify_frozen:
            row["max_frozen_daily_error_yuan"] = db.verify(preset, book[0])
        rows.append(row)
    output = {"database": db.path.name, "dataset_kind": db.kind, "parameters": vars(rules), "load_seconds": loaded-start,
              "simulate_seconds": finished-loaded, "results": rows}
    if args.export:
        args.export.mkdir(parents=True, exist_ok=False)
        (args.export/"run.json").write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf8")
        for key, i in (("daily", 0), ("fills", 1)):
            pd.concat([b[i] for b in books.values()]).to_csv(
                args.export/f"{key}.csv", index=False, encoding="utf-8-sig")
    if args.json:
        print(json.dumps(output, ensure_ascii=False, indent=2))
    else:
        print(f"Dataset: {db.kind} | simulated from input prices and targets")
        print(pd.DataFrame(rows).to_string(index=False))
        print(f"load {loaded-start:.3f}s | simulate {finished-loaded:.3f}s")


if __name__ == "__main__":
    main()
