"""Rebuild the public example using invented identifiers, prices and paper NAVs."""
import argparse
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from strategy_board import board

SESSION = "2025-02-19"
PREVIOUS = "2025-02-18"
PERIOD = "2025-01-31"
STRATEGY = "虚构组合"


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def make_project(root):
    """Create one complete native project under a new output directory."""
    outputs = root / "outputs"
    outputs.mkdir(parents=True, exist_ok=False)
    account = outputs / "主策略模拟盘"
    weights = {"DEMO-A": 0.3, "DEMO-B": 0.25, "DEMO-F": 0.15}
    selection = account / "采集" / PERIOD / "四因子选股.json"
    write_json(selection, {
        "period": PERIOD, "weights": {STRATEGY: weights},
        "names": {"DEMO-A": "示例甲号", "DEMO-B": "示例乙号", "DEMO-F": "示例组合 ETF"},
        "selected": {"样本工业": ["DEMO-A", "DEMO-B"], "样本基金": ["DEMO-F"]}
    })
    days = ["2025-02-17", PREVIOUS, SESSION, "2025-02-20"]
    write_json(account / "采集" / "日历" / "demo.json",
               [{"calendar_date": day, "is_trading_day": "1"} for day in days])
    write_json(account / "账户登记.json", {"account_id": "fictional-demo"})
    write_json(account / "latest.json", {
        "account_id": "fictional-demo", "strategy": STRATEGY, "status": "已结算",
        "first_session": PREVIOUS, "last_valuation": SESSION, "settled_sessions": 2,
        "initial_cents": 1000000, "equity_cents": 1006000, "cash_cents": 390000,
        "positions": {"DEMO-A": 3100, "DEMO-B": 1950, "DEMO-F": 1030, "DEMO-X": 80},
        "signal_day": SESSION, "signal": {"scale": 0.9}, "next_session": "2025-02-20",
        "plan": {"period": PERIOD, "valid_from": PREVIOUS, "normal_weights": weights,
                 "names": {"DEMO-X": "示例存量持仓"},
                 "selection_sha256": sha256(selection.read_bytes()).hexdigest()},
        "satellite": {"status": "演示已启用", "signal_day": PREVIOUS, "valid_from": SESSION,
                      "selected": {"DEMO-A": "样本卫星"}, "target_weights": {"DEMO-A": 0.05}}
    })
    with closing(sqlite3.connect(account / "账本.sqlite")) as db:
        with db:
            db.execute("create table accounts (book text primary key, principal real)")
            db.execute("insert into accounts values (?, ?)", (STRATEGY, 10000))
            db.execute("create table ledger (day text, kind text, body text)")
            for day, nav in [(PREVIOUS, 10020), (SESSION, 10060)]:
                body = json.dumps({"books": {STRATEGY: {"nav": nav}}})
                db.execute("insert into ledger values (?, ?, ?)", (day, "交易日结算", body))
    quote = {"day": SESSION, "previous_day": PREVIOUS, "source": "人工构造的虚构数据"}
    write_json(outputs / "策略看盘" / "quotes.json", {
        "day": SESSION, "previous_day": PREVIOUS, "updated": SESSION + "T17:00:00+08:00",
        "source": quote["source"],
        "quotes": {"DEMO-A": dict(quote, close=10.2, prev_close=10),
                   "DEMO-B": dict(quote, close=19.8, prev_close=20),
                   "DEMO-F": dict(quote, close=1.005, prev_close=1, kind="ETF")},
        "benchmarks": {
            "样本工业": dict(quote, name="虚构工业指数", code="DEMO-I", close=100.5, prev_close=100,
                         basis="虚构指数点位", proxy=False),
            "样本基金": dict(quote, name="虚构基金指数", code="DEMO-J", close=100.4, prev_close=100,
                         basis="虚构代理指数", proxy=True)}
    })


def demo_snapshot(project):
    value = board(project, as_of_time=datetime.fromisoformat(SESSION + "T18:00:00+08:00"))
    value["dataset_mode"] = "demo"
    return value


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-dir", type=Path, help="Also retain the invented native inputs here")
    parser.add_argument("--snapshot", type=Path, required=True, help="Output JSON snapshot")
    args = parser.parse_args()
    with TemporaryDirectory() as temporary:
        project = args.project_dir or Path(temporary)
        make_project(project)
        write_json(args.snapshot, demo_snapshot(project))
