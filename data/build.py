"""Build the public vintage, import licensed local inputs, or regenerate the artificial fixture."""
import argparse
import csv
from contextlib import closing, contextmanager
from hashlib import sha256
import math
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from backtest.frozen import NAMES, open_database

PUBLIC = HERE / "research-public.sqlite"
LABELS = {label: preset for preset, label in NAMES.items()}
FEATURES = "symbol r63 r126 tail trend mom risk confirmed known full theme day panel"
PRIVATE_METRICS = ("order_yoy", "share_delta", "share_rank")
BAR_COLUMNS = "day symbol ao ac buy sell open high low close volume source ah al".split()
BASE_BARS = "day symbol open close ao ac buy sell".split()
EVENT_KEY = "symbol theme metric period_end published".split()
FROZEN = {
    "source": "fb5f44e4fd7def354fa842bcf973a95dd9a8391e252cb33934716ca2d9177de4",
    "fills": "13b7eb54cd09586fa885c8893721feb7aaed2811900daa0268be6e0a146dad6c",
    "targets": "b7ae9a63d686ebcd1578f81ad3dc0d4a6205983dca008f348d9dc7c49e7cb310",
}


@contextmanager
def new_database(output):
    """Build beside the requested output and publish without replacing an existing file."""
    output = Path(output).resolve()
    if output.exists():
        raise ValueError(f"Choose a new output file: {output}")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp) / "new.sqlite"
        with closing(sqlite3.connect(staged.as_uri(), uri=True)) as conn:
            yield conn, staged
            conn.commit()
            if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("SQLite integrity check failed")
        os.link(staged, output)


def meta(conn, **values):
    conn.executemany("INSERT OR REPLACE INTO metadata VALUES (?,?)", values.items())


def init(conn):
    conn.executescript((HERE / "schema.sql").read_text(encoding="utf-8"))


def attach(conn, path):
    conn.execute("ATTACH DATABASE ? AS original", (Path(path).resolve().as_uri() + "?mode=ro",))


def copy_fields(conn, table, fields=None):
    columns = (fields.split() if fields else
               [r[1] for r in conn.execute(f'PRAGMA main.table_info("{table}")')])
    names = ",".join(f'"{x}"' for x in columns)
    conn.execute(f'INSERT INTO main."{table}"({names}) SELECT {names} FROM original."{table}" ORDER BY rowid')


def append_fills(rows):
    for item in rows:
        units, price, internal = (float(item[k]) for k in ("复权单位变动", "复权开盘", "内转单位"))
        yield (item["日期"], LABELS[item["组合"]], item["分仓"], item["代码"],
               "buy" if units > 0 else "sell", abs(units * price * 1e6),
               float(item["费用元"]), abs(internal * price * 1e6))


def load_fills(conn, rows):
    conn.executemany("""INSERT INTO reference_fills(day,preset,sleeve,symbol,direction,
                        gross_yuan,fee_yuan,internal_yuan) VALUES (?,?,?,?,?,?,?,?)""",
                     append_fills(rows))
    for preset, label in NAMES.items():
        conn.execute("INSERT INTO strategy_catalog SELECT ?,?,count(*) FROM reference_fills WHERE preset=?",
                     (preset, label, preset))


def history(args):
    for key, expected in FROZEN.items():
        if sha256(getattr(args, key).read_bytes()).hexdigest() != expected:
            raise ValueError(f"{key} differs from the reviewed input vintage")
    with new_database(args.output) as (conn, _):
        init(conn)
        attach(conn, args.source)
        for table in ("sessions", "regime", "core_target", "etf_mapping", "member_day", "member_sources",
                      "member_evidence", "evidence_coverage", "hard_exits", "reference_nav", "etf_sources"):
            copy_fields(conn, table)
        copy_fields(conn, "instruments", "symbol kind satellite_candidate core_candidate")
        copy_fields(conn, "evidence", "symbol theme metric published period_end frequency source prior_source strict_order expires")
        copy_fields(conn, "weekly_factor", FEATURES)
        conn.execute("INSERT INTO bar_keys SELECT day,symbol FROM original.bars")
        conn.execute("""INSERT INTO metadata SELECT key,value FROM original.metadata
                        WHERE key IN ('first_close','first_execution','last_close','warmup_from')""")
        with args.fills.open(encoding="utf-8-sig", newline="") as f:
            load_fills(conn, csv.DictReader(f))
        with args.targets.open(encoding="utf-8-sig", newline="") as f:
            conn.executemany("INSERT INTO weekly_target VALUES (?,?,?,?)",
                             ((LABELS[r["组合"]], r["信号日"], r["代码"], r["主题"]) for r in csv.DictReader(f)))
        meta(conn, dataset_kind="historical_outputs", evidence_values="withheld", schema_version="1",
             rights="CC BY 4.0 (project contributions only)", vintage="2026-09-30")


def valid_number(text, *, positive=False):
    n = float(text)
    if not math.isfinite(n) or (positive and n <= 0):
        raise ValueError(f"Invalid numerical input: {text!r}")
    return n


def read_csv_rows(path, required):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = set(required) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Missing CSV columns in {path.name}: {sorted(missing)}")
        yield from reader


def import_bars(conn, path):
    keys = set(conn.execute("SELECT day,symbol FROM bar_keys"))
    def records():
        for r in read_csv_rows(path, BASE_BARS):
            if (r["day"], r["symbol"]) not in keys:
                continue
            for k in ("buy", "sell"):
                if r[k] not in ("0", "1"):
                    raise ValueError(f"{k} must be 0 or 1: {r['day']} {r['symbol']}")
                r[k] = int(r[k])
            for k in ("open", "close", "ao", "ac", "high", "low", "ah", "al"):
                r[k] = valid_number(r[k], positive=True) if r.get(k) else None
            r["volume"] = valid_number(r["volume"]) if r.get("volume") else None
            if r["volume"] is not None and r["volume"] < 0:
                raise ValueError("volume must be nonnegative")
            if any(r[k] is None for k in ("open", "close", "ao", "ac")):
                raise ValueError(f"Missing price: {r['day']} {r['symbol']}")
            r["source"] = "local_csv"
            yield tuple(r.get(k) for k in BAR_COLUMNS)
    insert = "INSERT INTO bars VALUES (" + ",".join("?" for _ in BAR_COLUMNS) + ")"
    conn.executemany(insert, records())


def import_evidence(conn, rows):
    keys = set(conn.execute("SELECT symbol,theme,metric,period_end,published FROM evidence"))
    seen = set()
    for row in rows:
        key = tuple(row[k] for k in EVENT_KEY)
        if key not in keys or key in seen:
            raise ValueError(f"Unknown or duplicate evidence key: {key}")
        seen.add(key)
        conn.execute("""UPDATE evidence SET value=? WHERE
                     (symbol,theme,metric,period_end,published)=(?,?,?,?,?)""",
                     (valid_number(row["value"]), *key))
    if seen != keys:
        raise ValueError(f"Missing {len(keys-seen)} evidence observations")
    for metric in PRIVATE_METRICS:
        conn.execute(f"""UPDATE weekly_factor AS w SET {metric}=(
            SELECT value FROM evidence AS e WHERE e.symbol=w.symbol AND e.theme=w.theme AND e.metric=?
            AND e.published<w.day AND w.day<=e.expires AND
            (w.panel='disclosed' OR e.metric<>'order_yoy' OR e.strict_order=1)
            ORDER BY period_end DESC,published DESC LIMIT 1)""", (metric,))
    # Public reference scores and eligibility must agree with the supplied vintage.
    mismatch = conn.execute("""SELECT count(*) FROM weekly_factor WHERE
        known <> (order_yoy IS NOT NULL OR share_delta IS NOT NULL) OR
        confirmed <> (coalesce(order_yoy,0)>0 OR coalesce(share_delta,0)>0) OR
        abs(full - (0.4*mom + 0.30*min(100,max(0,50+coalesce(order_yoy,0))) +
                    0.20*min(100,max(0,50+25*coalesce(share_delta,0))) +
                    0.05*(CASE WHEN share_rank=1 THEN 100 WHEN share_rank<=3 THEN 80
                         WHEN share_rank<=5 THEN 60 WHEN share_rank IS NOT NULL THEN 40 ELSE 50 END) +
                    0.05*risk)) > 1e-9""").fetchone()[0]
    if mismatch:
        raise ValueError(f"Evidence disagrees with {mismatch} published weekly results")
    meta(conn, evidence_values="complete")


def hydrate(args):
    with new_database(args.output) as (conn, _):
        with closing(open_database(args.public)) as public:
            if public.execute("SELECT value FROM metadata WHERE key='dataset_kind'").fetchone() != ("historical_outputs",):
                raise ValueError("Expected the public historical database")
            public.backup(conn)
        if args.source:
            if args.evidence_csv:
                raise ValueError("--evidence-csv is intended for --bars-csv")
            attach(conn, args.source)
            keys = ",".join(BAR_COLUMNS)
            conn.execute(f"INSERT INTO bars({keys}) SELECT {keys} FROM original.bars JOIN bar_keys USING(day,symbol)")
            fields = [*EVENT_KEY, "value"]
            rows = conn.execute("SELECT " + ",".join(fields) + " FROM original.evidence")
            import_evidence(conn, (dict(zip(fields, r)) for r in rows))
        else:
            import_bars(conn, args.bars_csv)
            if args.evidence_csv:
                import_evidence(conn, read_csv_rows(args.evidence_csv, [*EVENT_KEY, "value"]))
        missing = conn.execute("""SELECT k.day,k.symbol FROM bar_keys k JOIN sessions USING(day)
                   LEFT JOIN bars b USING(day,symbol) WHERE b.symbol IS NULL LIMIT 1""").fetchone()
        if missing:
            raise ValueError(f"Required execution-window quote missing: {missing}")
        meta(conn, dataset_kind="local_replay", rights="User-provided inputs subject to their own terms")


def templates(args):
    args.directory.mkdir(exist_ok=False)
    with closing(open_database(args.public)) as conn:
        with (args.directory / "bars.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow([*BASE_BARS, "volume"])
            w.writerows((*r, "", "", "", "", "", "", "") for r in conn.execute("SELECT day,symbol FROM bar_keys ORDER BY day,symbol"))
        with (args.directory / "evidence.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow([*EVENT_KEY, "value"])
            w.writerows((*r, "") for r in conn.execute("SELECT " + ",".join(EVENT_KEY) + " FROM evidence ORDER BY symbol,published,metric"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    h = sub.add_parser("history", help="re-export the reviewed archival inputs")
    for key in FROZEN:
        h.add_argument(f"--{key}", type=Path, required=True)
    h.add_argument("--output", type=Path, required=True)
    local = sub.add_parser("hydrate", help="prepare a local historical replay database")
    local.add_argument("--public", type=Path, default=PUBLIC)
    src = local.add_mutually_exclusive_group(required=True)
    src.add_argument("--source", type=Path)
    src.add_argument("--bars-csv", type=Path)
    local.add_argument("--evidence-csv", type=Path)
    local.add_argument("--output", type=Path, required=True)
    forms = sub.add_parser("templates", help="export CSV headers and every expected key")
    forms.add_argument("--public", type=Path, default=PUBLIC)
    forms.add_argument("--directory", type=Path, required=True)
    fixture = sub.add_parser("demo", help="regenerate synthetic inputs and their regression ledgers")
    fixture.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "demo":
        from demo import write_demo
        with new_database(args.output) as (conn, path):
            init(conn)
            write_demo(conn, path)
    else:
        {"history": history, "hydrate": hydrate, "templates": templates}[args.command](args)


if __name__ == "__main__":
    main()
