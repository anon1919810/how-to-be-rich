"""Recompute weekly momentum, downside risk and point-in-time disclosure scores."""
import argparse
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd

from .frozen import DATA, dataset_kind, open_database


def weekly(prices, active, ev, basic, start, themes):
    close, vol = prices["ac"], prices["volume"]
    days = close.index
    trading_price = close.where(vol.gt(0))
    mark = trading_price.ffill()
    ret = trading_price.ffill().pct_change(fill_method=None).where(trading_price.notna())
    ma = mark.rolling(60).mean()
    week = pd.DatetimeIndex(days).to_period("W-FRI")
    signal_days = [days[i]
                   for i in range(len(days)-1) if i >= 126 and days[i] >= start and week[i] != week[i+1]]
    info = []
    for d in signal_days:
        i = days.get_loc(d)
        theme = active.loc[d]
        current = theme.index[theme.ne("")]
        factors = pd.DataFrame(index=current)
        for length in (63, 126):
            first = days[i-length]
            start_names = active.loc[first]
            # Retain the original cohort through theme exits; only use an observed endpoint
            # (or a carried valuation for a temporarily suspended peer).
            returns = mark.iloc[i-5]/mark.loc[first]-1
            for g in themes:
                candidates = current[theme[current] == g]
                peers = returns[(start_names == g) & mark.loc[first].notna()].dropna()
                if basic is not None and len(peers):
                    # Once a constituent has delisted its last close cannot stand in
                    # for liquidation proceeds. Unpriced terminal values block this window.
                    retired = basic.delist_date.reindex(peers.index)
                    if (retired.notna() & retired.fillna("9999").le(days[i-5])).any():
                        factors.loc[candidates, f"r{length}"] = np.nan
                        continue
                overlap = peers.reindex(candidates)
                count = len(peers)-overlap.notna().astype(int)
                excess = returns.reindex(candidates)-(peers.sum()-overlap.fillna(0))/count.where(count >= 4)
                factors.loc[candidates, f"r{length}"] = excess.where(start_names.reindex(candidates).eq(g))
        es = {}
        for s in current:
            seq = ret[s].iloc[i-125:i+1].dropna()
            if len(seq) >= 100:
                es[s] = seq.nsmallest(int(np.ceil(len(seq)*.05))).mean()
        factors["tail"] = pd.Series(es, dtype=float)
        factors["trend"] = mark.loc[d, current].gt(ma.loc[d, current])
        eligible = (factors[["r63", "r126", "tail"]].notna().all(axis=1)
                    & trading_price.loc[d, current].notna())
        ranked = factors.loc[eligible, ["r63", "r126", "tail"]].rank(pct=True)*100
        factors["mom"] = ranked[["r63", "r126"]].mean(axis=1)
        factors["risk"] = ranked["tail"]
        known = ev[(ev.published < d) & (ev.expires >= d)].sort_values(["period_end", "published"]).drop_duplicates(
            ["symbol", "theme", "metric"], keep="last")
        for metric in ("order_yoy", "share_delta", "share_rank"):
            obs = known[known.metric == metric].set_index(["symbol", "theme"]).value
            factors[metric] = [obs.get((s, theme[s]), np.nan) for s in current]
        orders = (50+factors.order_yoy).clip(0, 100).fillna(50)
        change = (50+25*factors.share_delta).clip(0, 100).fillna(50)
        rank = factors.share_rank
        level = np.select([rank.eq(1), rank.le(3), rank.le(5), rank.notna()], [100, 80, 60, 40], default=50)
        factors["confirmed"] = factors.order_yoy.gt(0) | factors.share_delta.gt(0)
        factors["known"] = factors.order_yoy.notna() | factors.share_delta.notna()
        factors["full"] = .40*factors.mom+.30*orders+.20*change+.05*level+.05*factors.risk
        info.append(factors.assign(theme=theme, day=d).rename_axis("symbol").reset_index())
    return pd.concat(info, ignore_index=True)


def compute_panels(conn):
    """Build both historical disclosure variants from the same point-in-time inputs."""
    status = conn.execute("SELECT value FROM metadata WHERE key='evidence_values'").fetchone()
    if status and status[0] == "withheld":
        raise ValueError("Recomputing scores requires underlying disclosure values")
    start, end = conn.execute("SELECT min(day), max(day) FROM sessions").fetchone()
    basic = pd.read_sql_query(
        "SELECT symbol, delist_date FROM instruments WHERE satellite_candidate=1 ORDER BY symbol", conn
    ).set_index("symbol")
    days = pd.Index([d for d, in conn.execute(
        "SELECT DISTINCT day FROM bars WHERE day <= ? ORDER BY day", (end,)
    )], name="day")
    if len(days[days < start]) < 126:
        raise ValueError("Factor calculation requires at least 126 pre-sample trading sessions")
    bars = pd.read_sql_query(
        """SELECT b.day,b.symbol,b.ac,b.volume FROM bars b JOIN instruments i USING(symbol)
           WHERE i.satellite_candidate=1 AND b.day<=? ORDER BY b.day,b.symbol""", conn, params=(end,)
    )
    if bars.loc[bars.ac.notna(), "volume"].isna().any():
        raise ValueError("Factor calculation requires volume for each observed candidate close")
    prices = {key: bars.pivot(index="day", columns="symbol", values=key)
              .reindex(index=days, columns=basic.index) for key in ("ac", "volume")}
    members = pd.read_sql_query(
        "SELECT day,symbol,theme FROM member_day WHERE day<=?", conn, params=(end,)
    )
    active = (members.pivot(index="day", columns="symbol", values="theme")
              .reindex(index=days, columns=basic.index).astype(object).fillna(""))
    evidence = pd.read_sql_query(
        "SELECT symbol,theme,metric,value,published,period_end,expires,strict_order FROM evidence", conn
    )
    themes = [theme for theme, in conn.execute("SELECT theme FROM etf_mapping ORDER BY rowid")]
    strict = evidence.loc[evidence.metric.ne("order_yoy") | evidence.strict_order.eq(1)]
    frames = []
    for label, events in (("strict", strict), ("disclosed", evidence)):
        scores = weekly(prices, active, events, basic, start, themes)
        frames.append(scores.assign(panel=label))
    return pd.concat(frames, ignore_index=True)


def verify_panels(conn, actual):
    """Check every weekly row, including its eligibility, reference score, and date."""
    keys = ["panel", "day", "symbol"]
    expected = pd.read_sql_query("SELECT * FROM weekly_factor", conn).set_index(keys).sort_index()
    actual = actual.set_index(keys).sort_index().reindex(columns=expected.columns)
    pd.testing.assert_frame_equal(actual, expected, check_dtype=False, check_exact=False,
                                  atol=1e-10, rtol=1e-12)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATA / "demo.sqlite")
    parser.add_argument("--verify", action="store_true", help="Compare both panels to stored weekly_factor")
    parser.add_argument("--export", type=Path, help="Write a new CSV containing the reconstructed factors")
    args = parser.parse_args()
    with closing(open_database(args.db)) as conn:
        kind = dataset_kind(conn)
        if kind == "historical_outputs":
            parser.error("Factor reconstruction requires the synthetic demo or hydrated market inputs")
        frame = compute_panels(conn)
        if args.verify:
            verify_panels(conn, frame)
        if args.export:
            frame.to_csv(args.export, mode="x", index=False)
    print(f"{kind}: {len(frame)} factor rows" + (" verified" if args.verify else ""))


if __name__ == "__main__":
    main()
