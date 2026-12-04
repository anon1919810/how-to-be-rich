"""Shared-cash, opening-price execution for the core and satellite sleeves."""
import numpy as np
import pandas as pd


def simulate(name, market, schedule, mapping, basic, *, match=None, fixed=False, hard_exits=None, entry_minimum=None):
    days, syms, p, monthly, reg, _ = market
    size = len(syms)
    index = {s: i for i, s in enumerate(syms)}
    qty = np.zeros((2, size))
    goal = np.zeros_like(qty)
    budget = np.zeros_like(qty)
    pending = np.zeros_like(qty, dtype=bool)
    mark = np.zeros(size)
    cash = 1.
    fills = []
    records = []
    exposures = {}
    values = []
    unit_rows = []
    theme_for = {}
    dl = {}
    for s in syms.intersection(basic.index):
        end = basic.at[s, "delist_date"]
        if pd.notna(end) and days[0] <= end <= days[-1]:
            i = np.searchsorted(days, end)
            if i < len(days):
                dl.setdefault(days[i], []).append(index[s])

    def set_goals(side, weights, equity):
        pending[side] = qty[side] > 1e-14
        goal[side] = 0.
        budget[side] = 0.
        for s, w in weights.items():
            if w <= 0:
                continue
            j = index[s]
            pending[side, j] = True
            goal[side, j] = np.nan
            budget[side, j] = w*equity
    active = {}
    sats = {}
    prev_level = None
    for i in range(1, len(days)):
        prev, day = days[i-1], days[i]
        if day in dl:
            assert not (qty[:, dl[day]] > 1e-12).any(), (name, day, "退市持仓")
        op, cl = p["ao"][i], p["ac"][i]
        valid = np.isfinite(op) & (op > 0)
        opening_mark = np.where(valid, op, mark)
        equity = cash+qty.sum(axis=0)@opening_mark
        level = reg.at[prev]
        core_event = prev in monthly or level != prev_level
        if prev in monthly:
            active = monthly[prev]
        if core_event:
            set_goals(0, {s: w*level for s, w in active.items()}, equity)
        if prev in schedule:
            sats = dict(schedule[prev])
        removed = (hard_exits or {}).get(prev, set())
        for s in removed:
            sats.pop(s, None)
        change = core_event or prev in schedule or bool(removed)
        if match is not None:
            change = day in match
            if change:
                weights = {}
                for g, w in match[day].items():
                    et = mapping[g]
                    weights[et] = weights.get(et, 0)+w
                set_goals(1, weights, equity)
        elif fixed:
            if change:
                weights = {}
                for g in mapping:
                    et = mapping[g]
                    weights[et] = weights.get(et, 0)+.05*level
                set_goals(1, weights, equity)
        elif change:
            weights = {}
            for s, g in sats.items():
                theme_for[s] = g
                if core_event:
                    core_weight = active.get(s, 0)*level
                else:
                    core_weight = qty[0, index[s]]*opening_mark[index[s]]/equity
                weights[s] = max(0., min(.03*level, .06*level-core_weight))
            set_goals(1, weights, equity)
        prev_level = level
        priceable = pending & np.isnan(goal) & valid
        if entry_minimum is not None:
            cannot_start = priceable[1] & (qty[1] <= 1e-12) & (budget[1]*1e6 < entry_minimum[i] * 1.0008)
            goal[1, cannot_start] = 0.
            priceable[1, cannot_start] = False
        np.divide(budget, op, out=goal, where=priceable)
        wanted = np.where(pending & np.isfinite(goal) & valid, goal-qty, 0.)
        # Opposing sub-account movements are internal transfers at a valid opening mark.
        cross = np.where((wanted[0]*wanted[1] < 0) & (p['buy'][i] | p['sell'][i]),
                         np.sign(wanted[0])*np.minimum(np.abs(wanted[0]), np.abs(wanted[1])), 0.)
        internal = np.stack([cross, -cross])
        wanted -= internal
        external = np.zeros_like(qty)
        fees = np.zeros_like(qty)
        px0 = np.where(valid, op, 0.)
        for sign, allow, rate in [(-1, p['sell'][i], .0013), (1, p['buy'][i], .0008)]:
            side = allow & (np.sign(wanted) == sign) & (np.abs(wanted)*px0 > 1e-11)
            demand = np.where(side, wanted, 0.)
            amount = demand.sum(axis=0)@px0
            factor = min(1., max(cash, 0.)/(amount*(1+rate))) if sign == 1 and amount > 0 else 1.
            executed = demand*factor
            fee = np.abs(executed)*px0*rate
            external += executed
            fees += fee
            cash -= amount*factor+fee.sum()
        delta = internal+external
        qty += delta
        done = np.isfinite(goal) & (np.abs(goal-qty)*opening_mark < 1e-10)
        pending[done] = False
        for k, j in np.argwhere(np.abs(delta)*px0 > 1e-12):
            fills.append((day, name, ("核心", "卫星")[k], syms[j],
                         delta[k, j], op[j], fees[k, j]*1e6, internal[k, j]))
        if match is None and not fixed and (change or np.any(np.abs(delta[1])*px0 > 1e-12)):
            amount = {}
            for j in np.flatnonzero(qty[1] > 1e-14):
                g = theme_for[syms[j]]
                amount[g] = amount.get(g, 0)+qty[1, j]*opening_mark[j]/equity
            exposures[day] = amount
        mark = np.where(np.isfinite(cl) & (cl > 0), cl, mark)
        assert cash >= -1e-8 and qty.min() >= -1e-11 and (mark[qty.sum(axis=0) > 1e-14] > 0).all()
        position = qty*mark
        nav = cash+position.sum()
        records.append((day, name, nav*1e6, cash*1e6, position[1].sum()*1e6, fees.sum()*1e6))
        values.append(position[1].copy())
        unit_rows.append(qty[1].copy())
    return (pd.DataFrame([(days[0], name, 1e6, 1e6, 0., 0.)]+records,
                         columns=["日期", "组合", "净值元", "现金元", "卫星市值元", "当日费用元"]),
            pd.DataFrame(fills, columns=["日期", "组合", "分仓", "代码", "复权单位变动", "复权开盘", "费用元", "内转单位"]),
            exposures, pd.DataFrame(np.vstack([np.zeros(size), values]), index=days, columns=syms)*1e6,
            pd.DataFrame(np.vstack([np.zeros(size), unit_rows]), index=days, columns=syms))
