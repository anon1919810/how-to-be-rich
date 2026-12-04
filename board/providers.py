"""Optional upstream adapters from the strategy desk. No bundled market history."""
from datetime import datetime
import json
import math
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen


INDICES = {
    "通信": ("申万", "801770", "申万一级通信", ""),
    "电子": ("申万", "801080", "申万一级电子", ""),
    "有色金属": ("申万", "801050", "申万一级有色金属", ""),
    "食品饮料": ("申万", "801120", "申万一级食品饮料", ""),
    "工程机械": ("申万", "801077", "申万二级工程机械", ""),
    "光模块": ("中证", "931723", "中证光通信主题指数", "覆盖光模块及元器件、光纤光缆、数据中心及电信运营"),
    "半导体设备": ("申万", "850818", "申万三级半导体设备", ""),
    "算力芯片": ("申万", "850814", "申万三级数字芯片设计", "数字芯片设计还包括其他用途的芯片"),
    "红利低波ETF": ("中证", "H30269", "中证红利低波动指数", ""),
    "沪深300": ("中证", "000300", "沪深300指数", ""),
    "中证1000": ("中证", "000852", "中证1000指数", ""),
}


def exchange_symbol(symbol):
    symbol = symbol.upper()
    if re.fullmatch(r"(SH|SZ)\d{6}", symbol):
        return symbol[:2].lower() + "." + symbol[2:]
    if re.fullmatch(r"\d{6}\.(SH|SZ)", symbol):
        return symbol[-2:].lower() + "." + symbol[:6]
    raise ValueError("在线源需要沪深交易代码，如 600000.SH 或 sh510300")


def http_json(url):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    for attempt in range(2):
        try:
            with urlopen(request, timeout=10) as response:
                return json.load(response)
        except (OSError, ValueError):
            if attempt:
                raise


def records(result):
    values = []
    while result.error_code == "0" and result.next():
        values.append(dict(zip(result.fields, result.get_row_data())))
    if result.error_code != "0":
        raise ValueError(result.error_msg)
    return values


def prices(prev, day, close, reference, source):
    close, reference = float(close), float(reference)
    if not all(math.isfinite(x) and x > 0 for x in (close, reference)):
        raise ValueError("收盘价或前收盘基准无效")
    return dict(day=day, previous_day=prev, close=close, prev_close=reference,
                change=close / reference - 1, source=source)


def tencent(symbol, prev, day):
    code = exchange_symbol(symbol).replace(".", "")
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={code},day,{prev},{day},2,"
    packet = http_json(url)
    bars = packet["data"][code]["day"]
    snap = packet["data"][code]["qt"][code]
    stamp = str(snap[30])
    if (packet["code"] != 0 or [r[0] for r in bars] != [prev, day] or snap[2] != code[2:]
            or len(stamp) < 12 or stamp[:8] != day.replace("-", "") or stamp[8:12] < "1500"
            or float(snap[3]) != float(bars[-1][2])):
        raise ValueError("腾讯日线与同日收盘快照不匹配")
    result = prices(prev, day, bars[-1][2], snap[4], "腾讯证券日线及收盘快照")
    result.update(url=url, prior_session_close=float(bars[0][2]), basis="行情当日前收盘参考价",
                  return_basis="当日收盘价相对行情前收盘参考价", trading=float(bars[-1][5]) > 0)
    return result


def stock_quote(symbol, prev, day, client):
    code = exchange_symbol(symbol)
    rows = records(client.query_history_k_data_plus(code, "date,code,close,preclose,tradestatus",
                   prev, day, frequency="d", adjustflag="3"))
    if ([r["date"] for r in rows] != [prev, day] or any(r["code"] != code for r in rows)
            or rows[-1]["tradestatus"] not in ("0", "1")):
        raise ValueError("无相邻交易日不复权日线或状态无效")
    r = rows[-1]
    return dict(prices(prev, day, r["close"], r["preclose"], "BaoStock 不复权日线"),
                prior_session_close=float(rows[0]["close"]), trading=r["tradestatus"] == "1",
                basis="行情当日前收盘参考价", return_basis="当日收盘价相对行情前收盘参考价",
                url="https://www.baostock.com/")


def benchmark(spec, prev, day):
    publisher, code, name, limitation = spec
    if publisher == "申万":
        level = name[2:4] + "行业"
        params = urlencode(dict(page=1, page_size=2, index_type=level, type="DAY", swindexcode=code,
                                start_date=prev, end_date=day))
        url = "https://www.swsresearch.com/institute-sw/api/index_analysis/index_analysis_report/?" + params
        try:
            report = http_json(url)["data"]
            if report["count"] != 2 or any(r["swindexcode"] != code for r in report["results"]):
                raise ValueError("申万两日报表缺失")
            rows = [(r["bargaindate"][:10], r["closeindex"], r["markup"]) for r in report["results"]]
        except (ValueError, KeyError, TypeError, OSError):
            url = f"https://www.swsresearch.com/institute-sw/api/index_publish/trend/?swindexcode={code}&period=DAY"
            rows = [(r["bargaindate"], r["closeindex"], r["markup"]) for r in http_json(url)["data"]
                    if r["swindexcode"] == code and r["bargaindate"] in (prev, day)]
    else:
        start, end = prev.replace("-", ""), day.replace("-", "")
        url = f"https://www.csindex.com.cn/csindex-home/perf/index-perf?indexCode={code}&startDate={start}&endDate={end}"
        rows = [(datetime.strptime(r["tradeDate"], "%Y%m%d").date().isoformat(), r["close"], r["changePct"])
                for r in http_json(url)["data"] if r["indexCode"] == code]
    rows.sort()
    if [r[0] for r in rows] != [prev, day]:
        raise ValueError("指数发布方缺相邻两日收盘点位")
    quote = prices(prev, day, rows[1][1], rows[0][1], publisher + "指数官方日线")
    if not math.isclose(quote["change"] * 100, float(rows[1][2]), abs_tol=.011):
        raise ValueError("指数收盘点位与发布方涨跌幅不符")
    return dict(quote, name=name, code=code, proxy=bool(limitation), basis=limitation or "价格指数",
                url=url, return_basis="相邻交易日价格指数收盘点位", published_change_pct=rows[1][2])
