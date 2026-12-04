"""Import owned CSV quotes or collect published closes into a local watchlist board."""
import argparse
from contextlib import contextmanager
import csv
from datetime import date, datetime, timedelta
import json
import math
import os
from pathlib import Path
import socket
import tempfile

from providers import INDICES, benchmark, prices, records, stock_quote, tencent
from strategy_board import SHANGHAI


def csv_rows(path, fields):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing = set(fields.split()) - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"{path.name} 缺少列 {', '.join(sorted(missing))}")
        return [{k: (v or "").strip() for k, v in row.items() if k} for row in reader]


def read_watchlist(path):
    rows = csv_rows(path, "code name kind industry target_weight")
    seen = set()
    for row in rows:
        code = row["code"]
        if not code or code in seen or not row["industry"] or not row["name"] or row["kind"] not in ("stock", "ETF"):
            raise ValueError("自选清单要求唯一代码、名称、行业，以及 stock 或 ETF 类型")
        seen.add(code)
        weight = float(row["target_weight"])
        if not 0 <= weight <= 1:
            raise ValueError("目标权重应在 0 至 1 之间")
        row["target_weight"] = weight
    if not rows or sum(r["target_weight"] for r in rows) > 1 + 1e-9:
        raise ValueError("自选清单为空或权重之和超过 1")
    return rows


def trading_pair(calendar, requested, now):
    rows = sorted((date.fromisoformat(r["date"]), r["is_trading_day"]) for r in calendar)
    if not rows or any(flag not in {"0", "1"} for _, flag in rows):
        raise ValueError("交易日历缺失或开休市标记无效")
    if any(b[0] - a[0] != timedelta(days=1) for a, b in zip(rows, rows[1:])):
        raise ValueError("日历必须逐自然日覆盖，包括休市日，且不能重复")
    days = [day.isoformat() for day, flag in rows if flag == "1"]
    today = now.date().isoformat()
    closed = [day for day in days if day < today or (day == today and now.hour >= 16)]
    chosen = requested or (closed[-1] if closed else None)
    if chosen not in closed or closed.index(chosen) == 0:
        raise ValueError("指定日期未收盘、非交易日或缺上一交易日")
    return days, rows[-1][0].isoformat(), closed[closed.index(chosen) - 1], chosen


@contextmanager
def baostock_session(enabled):
    if not enabled:
        yield None
        return
    try:
        import baostock
    except ImportError:
        yield None
        return
    timeout = socket.getdefaulttimeout()
    socket.setdefaulttimeout(10)
    connected = False
    try:
        try:
            connected = baostock.login().error_code == "0"
        except (RuntimeError, OSError):
            pass
        yield baostock if connected else None
    finally:
        try:
            if connected:
                baostock.logout()
        finally:
            socket.setdefaulttimeout(timeout)


def csv_prices(path, previous, day):
    raw = {}
    for row in csv_rows(path, "code day previous_day close prev_close source"):
        if row["day"] != day:
            continue
        code = row["code"]
        if code in raw:
            raise ValueError(f"同日行情代码重复：{code}")
        try:
            if row["previous_day"] != previous or not row["source"]:
                raise ValueError("前收日期不匹配或缺少数据来源")
            raw[code] = prices(previous, day, row["close"], row["prev_close"], row["source"])
            if row.get("prior_session_close"):
                prior = float(row["prior_session_close"])
                if not math.isfinite(prior) or prior <= 0:
                    raise ValueError("上一日实际收盘价无效")
                raw[code]["prior_session_close"] = prior
        except ValueError as exc:
            raw[code] = {"error": str(exc)}
    return raw


def atomic_save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8",
                                     suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def collect(args, now=None):
    now = now or datetime.now(SHANGHAI)
    watch = read_watchlist(args.watchlist)
    directory = args.output.expanduser().resolve()
    if (directory / "outputs" / "主策略模拟盘").is_dir():
        raise ValueError("请为自选看板选择独立的输出目录")
    groups = {r["industry"] for r in watch}
    indices = {group: spec for group, spec in INDICES.items() if group in groups}
    with baostock_session(args.online) as client:
        if args.calendar:
            calendar = csv_rows(args.calendar, "date is_trading_day")
        elif client is not None:
            anchor = date.fromisoformat(args.day) if args.day else now.date()
            rows = records(client.query_trade_dates(str(anchor - timedelta(days=45)), str(anchor)))
            calendar = [{"date": row["calendar_date"], "is_trading_day": row["is_trading_day"]} for row in rows]
        else:
            raise ValueError("请提供 --calendar，或在联网模式安装并连接 BaoStock 以取得交易日历")
        days, end, previous, day = trading_pair(calendar, args.day, now)
        imported = csv_prices(args.quotes, previous, day) if args.quotes else None
        warnings = []

        def resolve(code, fetch):
            try:
                if imported is None:
                    return fetch()
                row = imported.get(code)
                if not row or row.get("error"):
                    raise ValueError((row or {}).get("error", "CSV 缺同日行情"))
                return dict(row)
            except (OSError, RuntimeError, ValueError, TypeError, IndexError, KeyError) as exc:
                warnings.append(f"{code}：{exc}")
                return {"day": day, "previous_day": previous, "error": str(exc)}

        def security(row):
            if client is not None and row["kind"] == "stock":
                try:
                    return stock_quote(row["code"], previous, day, client)
                except (ValueError, KeyError, TypeError, IndexError, OSError, RuntimeError) as exc:
                    warnings.append(f"{row['code']} BaoStock 未核验，尝试腾讯收盘：{exc}")
            return tencent(row["code"], previous, day)

        quotes = {}
        for row in watch:
            quote = resolve(row["code"], lambda: security(row))
            quotes[row["code"]] = dict(quote, kind=row["kind"])
        benchmarks = {}
        for group, spec in indices.items():
            publisher, code, name, limitation = spec
            quote = resolve(code, lambda: benchmark(spec, previous, day))
            benchmarks[group] = dict(quote, name=name, code=code, proxy=bool(limitation),
                                     basis=limitation or "价格指数")
    path = directory / "watchlist-board.json"
    if args.online and path.is_file():
        old = json.loads(path.read_bytes()).get("feed", {})
        if old.get("origin") == "online" and (old.get("day"), old.get("previous_day")) == (day, previous):
            for section, entries in (("quotes", quotes), ("benchmarks", benchmarks)):
                for key, row in entries.items():
                    prior = old.get(section, {}).get(key, {})
                    if (row.get("error") and (prior.get("day"), prior.get("previous_day")) == (day, previous)
                            and prior.get("kind") == row.get("kind") and prior.get("code") == row.get("code")
                            and not prior.get("error") and prior.get("change") is not None):
                        entries[key] = prior
                        warnings.append(f"{key} 复核失败，保留上次核验的同日在线行情。")
    feed = dict(day=day, previous_day=previous, updated=now.isoformat(timespec="seconds"),
                origin="online" if args.online else "csv",
                quotes=quotes, benchmarks=benchmarks, warnings=warnings)
    payload = dict(schema_version=1, trading_days=days, calendar_end=end, watchlist=watch, feed=feed)
    atomic_save(path, payload)
    return path, feed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--calendar", type=Path, help="CSV including every civil day (date,is_trading_day)")
    parser.add_argument("--day", help="YYYY-MM-DD; defaults to the last completed session in the calendar")
    parser.add_argument("--output", type=Path, required=True, help="Dedicated local board directory")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--quotes", type=Path, help="Owned CSV day/previous_day/close/prev_close observations")
    source.add_argument("--online", action="store_true", help="Retrieve stock/ETF quotes and supported benchmarks")
    args = parser.parse_args()
    try:
        path, feed = collect(args)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(f"{path}  {feed['day']}  {len(feed['quotes'])} 只标的")
    for warning in feed["warnings"]:
        print(warning)
    return int(any(r.get("error") for section in ("quotes", "benchmarks") for r in feed[section].values()))


if __name__ == "__main__":
    raise SystemExit(main())
