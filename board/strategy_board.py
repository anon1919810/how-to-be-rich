"""Read-only view of the registered strategy, its settled ledger and closing quotes."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import sqlite3

SHANGHAI = timezone(timedelta(hours=8))


def primary_account(outputs):
    """Require the published account snapshot to match its registration."""
    folder = outputs / "主策略模拟盘"
    mandate = json.loads((folder / "账户登记.json").read_bytes())
    report = json.loads((folder / "latest.json").read_bytes())
    if not mandate.get("account_id") or report.get("account_id") != mandate["account_id"]:
        raise ValueError("账户登记与已发布账本不一致")
    if (report["status"] == "已登记，待启用"
            and datetime.now(SHANGHAI).date().isoformat() >= report["effective_date"]):
        report["status"] = "已启用，待首次结算"
    return report


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _date(value):
    try:
        return value if date.fromisoformat(value).isoformat() == value else None
    except (TypeError, ValueError):
        return None


def _calendar(outputs, warnings):
    calendar_files = [p for account in ("主策略模拟盘", "策略看盘")
                      for p in (outputs / account / "采集" / "日历").glob("*.json")]
    paths = sorted(calendar_files, key=lambda p: p.name, reverse=True)
    for path in paths:
        try:
            rows = json.loads(path.read_bytes())
            days = sorted({r["calendar_date"] for r in rows if r["is_trading_day"] == "1"})
            if days:
                return days, max(r["calendar_date"] for r in rows)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    warnings.append("缺少可核验的交易日历。")
    return [], None


def _selection(folder, report, warnings):
    plan = report.get("plan") or {}
    period = _date(plan.get("period"))
    if not period:
        warnings.append("主策略尚无已登记的月度计划。")
        return {}
    try:
        blob = (folder / "采集" / period / "四因子选股.json").read_bytes()
        if sha256(blob).hexdigest() != plan["selection_sha256"]:
            raise ValueError("摘要与登记记录不符")
        selection = json.loads(blob)
        if (selection["period"] != period
                or selection["weights"][report["strategy"]] != plan["normal_weights"]):
            raise ValueError("月份或组合权重与登记记录不符")
        return selection
    except (KeyError, ValueError, OSError) as exc:
        warnings.append(f"月度选股凭证待核验，核心计划行业归类暂停。{exc}")
        return {}


def _quote(raw, day, previous_day, valid_pair):
    qdate, prior = _date(raw.get("day")), _date(raw.get("previous_day"))
    close, previous = raw.get("close"), raw.get("prev_close")
    close = close if _number(close) and close > 0 else None
    previous = previous if _number(previous) and previous > 0 else None
    change = None
    if not raw or raw.get("error"):
        status = raw.get("error") or "缺行情"
    elif not valid_pair or (qdate, prior) != (day, previous_day):
        status = "日期不符"
    elif close is None or previous is None:
        status = "缺收盘价或前收"
    else:
        change = close / previous - 1
        status = "停牌，按已发布收盘价" if raw.get("trading") is False else "已核验"
    prior_close = raw.get("prior_session_close")
    return dict(close=close, previous_close=previous, day_return=change, quote_date=qdate,
                previous_date=prior, status=status, source=raw.get("source"), source_url=raw.get("url"),
                return_basis=raw.get("return_basis") or raw.get("basis"),
                prior_session_close=prior_close if _number(prior_close) and prior_close > 0 else None)


def _account(folder, report, days, warnings):
    last = report["last_valuation"]
    account = dict(strategy=report["strategy"], status=report["status"], first_session=report["first_session"],
                   last_valuation=last, settled_sessions=report["settled_sessions"],
                   positions_count=sum(v > 0 for v in report["positions"].values()),
                   equity_yuan=report["equity_cents"] / 100, cash_yuan=report["cash_cents"] / 100,
                   day_return=None, total_return=None, previous_date=None)
    if not last:
        return account
    try:
        with closing(sqlite3.connect((folder / "账本.sqlite").resolve().as_uri() + "?mode=ro",
                                     uri=True, timeout=2)) as db:
            db.execute("begin")
            principal, = db.execute("select principal from accounts where book=?",
                                    (report["strategy"],)).fetchone()
            rows = db.execute("select day,body from ledger where day<=? and kind='交易日结算' "
                              "order by day desc limit 2", (last,)).fetchall()
        if not rows or rows[0][0] != last or round(principal * 100) != report["initial_cents"]:
            raise ValueError("账本估值日或本金与发布快照不一致")
        nav = json.loads(rows[0][1])["books"][report["strategy"]]["nav"]
        if not _number(nav) or round(nav * 100) != report["equity_cents"] or principal <= 0:
            raise ValueError("账本净值与发布快照不一致")
        account["total_return"] = nav / principal - 1
        if len(rows) == 1 and last == report["first_session"]:
            account["day_return"] = nav / principal - 1
        elif len(rows) == 2 and last in days and days.index(last) > 0 and rows[1][0] == days[days.index(last) - 1]:
            previous = json.loads(rows[1][1])["books"][report["strategy"]]["nav"]
            if not _number(previous) or previous <= 0:
                raise ValueError("前一结算净值无效")
            account.update(previous_date=rows[1][0], day_return=nav / previous - 1)
        else:
            warnings.append("上一个交易日的账本估值未核验，账户单日收益暂缺。")
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        warnings.append(f"账户收益待核验。{exc}")
    return account


def _weighted(items):
    """Return (weight, contribution) only for a fully priced exposure, never renormalize gaps."""
    if any(weight is None for weight, change in items):
        return None, None
    weight = sum(w for w, change in items)
    if any(w > 0 and change is None for w, change in items):
        return weight, None
    return weight, sum(w * change for w, change in items if w)


def board(project: Path, *, as_of_time=None) -> dict:
    outputs = project / "outputs"
    folder = outputs / "主策略模拟盘"
    warnings = []
    watch = None
    if (project / "watchlist-board.json").is_file() and not folder.is_dir():
        watch = json.loads((project / "watchlist-board.json").read_bytes())
        if watch["schema_version"] != 1:
            raise ValueError("不支持的自选行情文件版本")
        days = watch["trading_days"]
        calendar_end = watch["calendar_end"]
        rows = watch["watchlist"]
        sectors = defaultdict(list)
        for row in rows:
            sectors[row["industry"]].append(row["code"])
        selection = {"selected": sectors}
        report = {"plan": {"names": {r["code"]: r["name"] for r in rows},
                           "normal_weights": {r["code"]: r["target_weight"] for r in rows}},
                  "signal": {"scale": 1}}
        feed = watch["feed"]
    else:
        report = primary_account(outputs)
        try:
            feed = json.loads((outputs / "策略看盘" / "quotes.json").read_bytes())
        except (OSError, ValueError):
            feed = {}
            warnings.append("行情快照尚不可用。")
        days, calendar_end = _calendar(outputs, warnings)
    warnings.extend(feed.get("warnings") or [])
    if report.get("error"):
        warnings.append("主账户更新待核验：" + report["error"])
    day, previous = _date(feed.get("day")), _date(feed.get("previous_day"))
    now = as_of_time or datetime.now(SHANGHAI)
    today = now.date().isoformat()
    expected = max((d for d in days if d < today or (d == today and now.hour >= 16)), default=None)
    valid_pair = bool(day in days and days.index(day) > 0 and days[days.index(day) - 1] == previous
                      and expected and day <= expected)
    if feed and not valid_pair:
        warnings.append("行情必须来自已完成的相邻交易日，日期未能核验，涨跌幅暂缺。")
    if calendar_end and today > calendar_end:
        warnings.append("本地交易日历待更新，最新应有行情日未知。")
        expected = None
    if expected and day and day < expected:
        warnings.append(f"行情停留在 {day}，最新应有收盘日为 {expected}。")

    plan = report.get("plan") or {}
    if watch is None:
        selection = _selection(folder, report, warnings)
    satellite = report.get("satellite") or {}
    weights = plan.get("normal_weights", {})
    scale = (report.get("signal") or {}).get("scale")
    if not _number(scale) or not 0 <= scale <= 1:
        scale = None
        warnings.append("最新风控系数待核验，目标权重和组合参考涨跌暂缺。")
    if satellite.get("error") and satellite["error"] != report.get("error"):
        warnings.append("卫星周检待核验：" + satellite["error"])
    if watch is not None:
        account = dict(status="自选组合未接入模拟账本", equity_yuan=None, cash_yuan=None,
                       day_return=None, total_return=None, positions_count=None, settled_sessions=None,
                       first_session=None, last_valuation=None, previous_date=None)
    else:
        account = _account(folder, report, days, warnings)
        if day and day < report["first_session"]:
            warnings.append("行情日早于账户首个交易日，仅展示当期计划成份的参考表现。")
        elif day and (not account["last_valuation"] or account["last_valuation"] < day):
            warnings.append(f"账户尚未结算至行情日 {day}。")
        elif day and account["last_valuation"] > day:
            warnings.append("账户估值日晚于行情日，请分别按所标日期阅读。")
    if day and plan.get("valid_from") and day < plan["valid_from"] and day >= report["first_session"]:
        warnings.append(f"月度计划于 {plan['valid_from']} 生效，所示组合测算使用此计划回看行情日。")
    if day and satellite.get("valid_from") and day < satellite["valid_from"]:
        warnings.append(f"测算包含 {satellite['valid_from']} 才可执行的卫星计划。")
    if day and report.get("signal_day") and report["signal_day"] < day:
        warnings.append(f"最新已发布风控信号截至 {report['signal_day']}。")

    quotes = feed.get("quotes", {})
    benchmarks = []
    for industry, raw in feed.get("benchmarks", {}).items():
        benchmarks.append(dict(industry=industry, name=raw.get("name") or industry,
                               code=raw.get("code"), basis=raw.get("basis"), proxy=bool(raw.get("proxy")),
                               **_quote(raw, day, previous, valid_pair)))
    by_industry = {b["industry"]: b for b in benchmarks}
    sectors = defaultdict(list)
    for industry, codes in selection.get("selected", {}).items():
        for code in codes:
            sectors[code].append(industry)
    satellite_selected = satellite.get("selected", {})
    satellite_targets = satellite.get("target_weights", {})
    held = {c: v for c, v in report.get("positions", {}).items() if v > 0}
    codes = dict.fromkeys([*weights, *satellite_selected, *satellite_targets, *held])
    # Retain each sleeve's exposure if the satellite selects a core holding.
    group_items = defaultdict(dict)
    members = []
    names = {**plan.get("names", {}), **selection.get("names", {}), **satellite.get("names", {})}
    for code in codes:
        raw = quotes.get(code, {})
        q = _quote(raw, day, previous, valid_pair)
        roles, parts = [], {}
        sat = code in satellite_selected or code in satellite_targets
        kind = "ETF" if code == "sh512890" or raw.get("kind") == "ETF" else "股票"
        if code in weights:
            roles.append("自选" if watch is not None else "核心")
            labels = sectors.get(code) or (["红利低波ETF"] if kind == "ETF" else ["行业待核验"])
            # Divide a shared core position across all its registered industry slots.
            for label in labels:
                parts[label] = weights[code] * scale / len(labels) if scale is not None else None
        if sat:
            roles.append("卫星")
            label = satellite_selected.get(code) or "卫星待核验"
            sw = satellite_targets.get(code)
            old = parts.get(label, 0)
            parts[label] = old + sw if old is not None and _number(sw) and 0 <= sw <= 1 else None
        if code in held:
            roles.append("持仓")
        for label, w in parts.items():
            group_items[label][code] = (w, q["day_return"])
        target, _ = _weighted([(w, q["day_return"]) for w in parts.values()])
        market_value = held.get(code, 0)
        industries = list(parts) or selection.get("universe", {}).get(code, [])
        members.append(dict(code=code, name=names.get(code) or raw.get("name") or code,
                            industry=" / ".join(industries) or "行业待核验", kind=kind, roles=roles,
                            target_weight=target, actual_weight=market_value / account["equity_yuan"]
                            if account["equity_yuan"] else None,
                            market_value_yuan=None if watch is not None else market_value, **q))

    groups = []
    for label, data in group_items.items():
        items = list(data.values())
        weight, contribution = _weighted(items)
        change = contribution / weight if weight and contribution is not None else None
        benchmark = by_industry.get(label, {})
        bm_change = benchmark.get("day_return")
        groups.append(dict(name=label, count=len(data), available=sum(r is not None for w, r in items),
                           target_weight=weight, contribution=contribution, day_return=change,
                           benchmark_return=bm_change, benchmark_name=benchmark.get("name"),
                           benchmark_proxy=benchmark.get("proxy"),
                           excess_return=change - bm_change if change is not None and bm_change is not None else None))
    total, reference = _weighted([(r["target_weight"], r["day_return"]) for r in members])
    if not weights or scale is None or not valid_pair:
        reference = None
    if not weights or scale is None or total is None or total > 1 + 1e-9:
        total = reference = None
    cash = max(0., 1 - total) if total is not None else None
    available = sum(m["day_return"] is not None for m in members)
    if available < len(members):
        warnings.append(f"行情覆盖 {available}/{len(members)} 只，缺价标的保留在名单中。")
    sources = dict.fromkeys(r["source"] for r in [*members, *benchmarks]
                            if r["day_return"] is not None and isinstance(r.get("source"), str))
    return dict(as_of=day, previous_date=previous, expected_date=expected, quote_updated=feed.get("updated"),
                quote_source=feed.get("source") or "、".join(sources) or None,
                return_basis="股票与ETF按当日行情前收参考价计算，除权日可与上一日实际收盘不同。指数按相邻收盘点位计算。",
                coverage=dict(available=available, total=len(members),
                              benchmarks_available=sum(b["day_return"] is not None for b in benchmarks),
                              benchmarks_total=len(benchmarks)), account=account,
                plan=dict(period=plan.get("period"), valid_from=plan.get("valid_from"),
                          signal_day=report.get("signal_day"), next_session=report.get("next_session"),
                          scale=scale, target_weight=total, cash_weight=cash, day_return=reference,
                          satellite_status=satellite.get("status"), satellite_signal_day=satellite.get("signal_day"),
                          satellite_valid_from=satellite.get("valid_from")),
                members=members, groups=groups, benchmarks=benchmarks, warnings=list(dict.fromkeys(warnings)))
