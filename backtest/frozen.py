"""Summarize archived daily portfolio ledgers without loading market prices."""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3


DATA = Path(__file__).resolve().parents[1] / "data"
NAMES = {
    "cash": "留现金",
    "momentum": "仅动量",
    "strict": "完整卫星",
    "etf": "三行业ETF固定预算",
    "confirmed-momentum": "同证据池动量",
    "disclosed": "公告新签口径",
    "matched-momentum": "ETF匹配动量",
    "matched-strict": "ETF匹配完整",
}


def open_database(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


def dataset_kind(conn):
    if conn.execute("PRAGMA application_id").fetchone()[0] != 0x53415431:
        raise ValueError("Expected a satellite research database (SAT1)")
    row = conn.execute("SELECT value FROM metadata WHERE key='dataset_kind'").fetchone()
    return row[0] if row else "local_replay"


def summarize_ledgers(path, presets):
    with closing(open_database(path)) as conn:
        kind = dataset_kind(conn)
        ledgers = defaultdict(list)
        for name, day, nav, cash, satellite, fee in conn.execute(
            'SELECT 组合, 日期, 净值元, 现金元, 卫星市值元, 当日费用元 FROM reference_nav ORDER BY 组合, 日期'
        ):
            ledgers[name].append((day, nav, cash, satellite, fee))
        has_catalog = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='strategy_catalog' AND type='table'"
        ).fetchone()
        fills = dict(conn.execute("SELECT preset, fills FROM strategy_catalog")) if has_catalog else {}
    results = []
    for preset in presets:
        rows = ledgers[NAMES[preset]]
        if len(rows) < 2:
            raise ValueError(f"No complete archived ledger for {preset}")
        initial, final = rows[0][1], rows[-1][1]
        span = (date.fromisoformat(rows[-1][0]) - date.fromisoformat(rows[0][0])).days
        peak, drawdown = initial, 0.0
        for _, nav, *_ in rows:
            peak = max(peak, nav)
            drawdown = max(drawdown, 1 - nav / peak)
        results.append({
            "preset": preset, "name": NAMES[preset], "start": rows[0][0], "end": rows[-1][0],
            "sessions": len(rows) - 1, "final_yuan": final, "total_return": final / initial - 1,
            "annual_return": (final / initial) ** (365.25 / span) - 1,
            "max_drawdown": drawdown,
            "mean_satellite_weight": sum(r[3] / r[1] for r in rows[1:]) / (len(rows) - 1),
            "fees_yuan": sum(r[4] for r in rows), "fills": fills.get(preset),
        })
    return {"dataset_kind": kind, "calculation": "archived_daily_ledgers", "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATA / "research-public.sqlite")
    parser.add_argument("--preset", nargs="+", choices=NAMES, default=list(NAMES))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = summarize_ledgers(args.db, args.preset)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(f"Dataset: {result['dataset_kind']} | archived daily ledgers")
    print(f"{'preset':20} {'final (CNY)':>16} {'total return':>14} {'max drawdown':>14}")
    for row in result["results"]:
        print(f"{row['preset']:20} {row['final_yuan']:16,.2f} "
              f"{row['total_return']:14.2%} {row['max_drawdown']:14.2%}")


if __name__ == "__main__":
    main()
