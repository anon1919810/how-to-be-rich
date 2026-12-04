"""Generate an artificial market from deterministic functions, then score and replay it."""
from datetime import date, timedelta
from math import cos, exp, sin

from backtest.factors import compute_panels
from backtest.fast_backtest import Research
from backtest.frozen import NAMES


def write_demo(conn, path):
    from build import load_fills, meta

    themes = ("光模块", "半导体设备", "算力芯片")
    stocks = [f"DEMO-S{i:02}" for i in range(18)]
    funds = [f"DEMO-ETF{i}" for i in range(3)]
    days = []
    day = date(2030, 1, 7)
    while len(days) < 316:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day += timedelta(days=1)
    start = 134
    meta(conn, dataset_kind="synthetic_demo", evidence_values="complete", rights="CC0-1.0",
         schema_version="1", first_close=days[start], first_execution=days[start+1],
         last_close=days[-1], warmup_from=days[0])
    conn.executemany("INSERT INTO etf_mapping VALUES (?,?)", zip(themes, funds))
    conn.executemany("INSERT INTO sessions VALUES (?,?)",
                     ((d, i) for i, d in enumerate(days[start:])))
    for j, symbol in enumerate(stocks + funds):
        is_stock = j < len(stocks)
        theme = themes[j // 6] if is_stock else themes[j-len(stocks)]
        conn.execute("INSERT INTO instruments VALUES (?,?,?,?,?,?,?)",
                     (symbol, f"Synthetic {symbol}", days[0], None,
                      "stock" if is_stock else "etf", is_stock, j in (0, 6, 12)))
        if is_stock:
            conn.executemany("INSERT INTO member_day VALUES (?,?,?)", ((d, symbol, theme) for d in days))
        previous = 18 + j * 4
        for i, d in enumerate(days):
            opening = previous * exp(.002 * sin(i*.37+j*.73))
            closing = opening * exp(.0006 + .00017*(j%6) + .006*cos(i*.035+j*.87) + .011*sin(i*.41+j))
            hi, lo = max(opening, closing)*1.003, min(opening, closing)*.997
            conn.execute("INSERT INTO bars VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (d, symbol, opening, closing, int((i+j)%113!=0), int((i+j)%157!=0),
                          opening, hi, lo, closing, 5000+(i*41+j*73)%3000, "synthetic", hi, lo))
            previous = closing
        if is_stock and j % 3 != 0:
            for offset, metric, value in (
                (5, "share_delta", (j%5-1)*.45), (5, "share_rank", j%7+1),
                (29, "order_yoy", (j%6-1)*11),
            ):
                conn.execute("""INSERT INTO evidence(symbol,theme,metric,value,published,period_end,
                             frequency,strict_order,expires) VALUES (?,?,?,?,?,?,?,?,?)""",
                             (symbol, theme, metric, value, days[start-offset], days[start-40],
                              "Y", int(metric=="order_yoy" and j%2==0), days[-1]))
    for i in range(start, len(days)):
        d = days[i]
        level = .5 if (i-start)//32%3 == 1 else 1.
        conn.execute("INSERT INTO regime(day,普跌减半) VALUES (?,?)", (d, level))
        if i == start or (i+1 < len(days) and d[:7] != days[i+1][:7]):
            conn.executemany("INSERT INTO core_target VALUES (?,?,?,?)",
                             ((d, f"demo-{j//6}", stocks[j], .25) for j in (0,6,12)))
    conn.execute("INSERT INTO bar_keys SELECT day,symbol FROM bars")
    panels = compute_panels(conn)
    panels.to_sql("weekly_factor", conn, if_exists="append", index=False)
    conn.commit()
    books = Research(path).compare(NAMES)
    for book in books.values():
        book[0].to_sql("reference_nav", conn, if_exists="append", index=False)
    load_fills(conn, (row for book in books.values() for row in book[1].to_dict("records")))
