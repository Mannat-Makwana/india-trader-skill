#!/usr/bin/env python3
"""india-analyst: the Earnings Analyst for NSE companies.

  facts.py TCS                    quarters, margins, year-on-year change, trailing 12 months
  facts.py RELIANCE --quarters 8
  facts.py INFY --json

Numbers: Yahoo Finance's fundamentals time series for SYMBOL.NS (free,
unofficial, consolidated figures in rupees). Yahoo's history for Indian
companies has gaps: a missing quarter is shown as missing, never filled in,
and a year-on-year change is only given when the same quarter a year
earlier is there. The official numbers are the results the company files
with NSE/BSE; check them before acting on a figure here.
"""

import argparse
import datetime as dt
import json
import os
import sys
import urllib.parse

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(_HERE, "india-core"), os.path.join(_HERE, "..", "india-core")]  # bundled copy first (claude.ai)
import indiacore as m  # noqa: E402

FIELDS = {
    "revenue": ["OperatingRevenue", "TotalRevenue"],
    "cost_of_revenue": ["CostOfRevenue"],
    "operating_income": ["OperatingIncome"],
    "pretax_income": ["PretaxIncome"],
    "net_income": ["NetIncomeFromContinuingOperationNetMinorityInterest", "NetIncome", "NetIncomeCommonStockholders"],
    "eps": ["DilutedEPS", "BasicEPS"],
}
CRORE = 1e7


def url_for(ysym, start, end):
    types = []
    for names in FIELDS.values():
        for n in names:
            types += ["quarterly" + n, "annual" + n]
    return "%s/ws/fundamentals-timeseries/v1/finance/timeseries/%s?type=%s&period1=%d&period2=%d" % (
        m.YAHOO_HOSTS[0], urllib.parse.quote(ysym, safe=""), ",".join(types), start, end)


def parse(doc):
    """-> {"quarterly": {date: {field: value}}, "annual": {...}}"""
    out = {"quarterly": {}, "annual": {}}
    raw = {}
    for r in ((doc or {}).get("timeseries") or {}).get("result") or []:
        t = (r.get("meta") or {}).get("type", [None])[0]
        if not t:
            continue
        raw[t] = {v["asOfDate"]: v["reportedValue"]["raw"] for v in (r.get(t) or []) if v and v.get("reportedValue")}
    for period in ("quarterly", "annual"):
        for field, names in FIELDS.items():
            for n in names:  # the first name that has data wins, per date
                for d, v in raw.get(period + n, {}).items():
                    out[period].setdefault(d, {}).setdefault(field, v)
    return out


def year_ago(d):
    y = dt.date.fromisoformat(d)
    try:
        return y.replace(year=y.year - 1).isoformat()
    except ValueError:
        return y.replace(year=y.year - 1, day=28).isoformat()


def analyse(data, n):
    q = data["quarterly"]
    dates = sorted(q)
    rows = []
    for d in dates[-n:]:
        x = q[d]
        rev = x.get("revenue")
        row = {"quarter": d, **x}
        if rev:
            if x.get("cost_of_revenue") is not None:
                row["gross_margin"] = (rev - x["cost_of_revenue"]) / rev * 100
            if x.get("operating_income") is not None:
                row["operating_margin"] = x["operating_income"] / rev * 100
            if x.get("net_income") is not None:
                row["net_margin"] = x["net_income"] / rev * 100
        ya = q.get(year_ago(d))
        if ya:
            for f in ("revenue", "operating_income", "net_income", "eps"):
                if x.get(f) is not None and ya.get(f):
                    row[f + "_yoy"] = (x[f] / ya[f] - 1) * 100
        rows.append(row)
    # expected quarter ends between the first and last date we have
    gaps = []
    if dates:
        first, last = dt.date.fromisoformat(dates[0]), dt.date.fromisoformat(dates[-1])
        d = first
        while d < last:
            mth = d.month + 3
            y = d.year + (mth - 1) // 12
            mth = (mth - 1) % 12 + 1
            nxt = dt.date(y, mth, 1)
            nxt = (nxt.replace(day=28) + dt.timedelta(days=4))
            nxt = nxt - dt.timedelta(days=nxt.day)
            if nxt.isoformat() not in q and nxt <= last:
                gaps.append(nxt.isoformat())
            d = nxt
    ttm = None
    last4 = dates[-4:]
    if len(last4) == 4 and not gaps[-3:] and all(q[d].get("revenue") for d in last4):
        span = (dt.date.fromisoformat(last4[-1]) - dt.date.fromisoformat(last4[0])).days
        if 260 <= span <= 290:
            ttm = {"revenue": sum(q[d]["revenue"] for d in last4),
                   "net_income": sum(q[d].get("net_income") or 0 for d in last4) if all(q[d].get("net_income") is not None for d in last4) else None,
                   "quarters": last4}
    annual = [{"year_end": d, **data["annual"][d]} for d in sorted(data["annual"])][-4:]
    return {"rows": rows, "gaps": gaps, "ttm": ttm, "annual": annual}


def cr(v):
    return "-" if v is None else m.group_in("%.0f" % (v / CRORE))


def pctf(v):
    return "" if v is None else "%+.1f%%" % v


def render(sym, name, res, today=None):
    out = ["%s (%s): consolidated results, rupees crore (Yahoo Finance, unofficial)." % (sym, name)]
    out.append("%-11s %10s %8s %10s %8s %10s %8s %7s %7s %7s %8s" % (
        "quarter", "revenue", "y/y", "op.income", "y/y", "net inc.", "y/y", "gross%", "op%", "net%", "EPS"))
    for r in res["rows"]:
        out.append("%-11s %10s %8s %10s %8s %10s %8s %7s %7s %7s %8s" % (
            r["quarter"], cr(r.get("revenue")), pctf(r.get("revenue_yoy")), cr(r.get("operating_income")),
            pctf(r.get("operating_income_yoy")), cr(r.get("net_income")), pctf(r.get("net_income_yoy")),
            "%.1f" % r["gross_margin"] if r.get("gross_margin") is not None else "-",
            "%.1f" % r["operating_margin"] if r.get("operating_margin") is not None else "-",
            "%.1f" % r["net_margin"] if r.get("net_margin") is not None else "-",
            "%.2f" % r["eps"] if r.get("eps") is not None else "-"))
    if res["rows"] and today:
        last = dt.date.fromisoformat(res["rows"][-1]["quarter"])
        age = (today - last).days
        if age > 150:
            out.append("STALE: Yahoo's latest quarter for %s ends %s, %d months ago; newer results exist on NSE/BSE."
                       % (sym, last.isoformat(), age // 30))
    if res["gaps"]:
        out.append("Missing from Yahoo: the quarters ending %s. Not filled in; no y/y where the year-earlier quarter is missing."
                   % ", ".join(res["gaps"]))
    if res["ttm"]:
        t = res["ttm"]
        out.append("Trailing 12 months (%s to %s): revenue %s crore%s." % (
            t["quarters"][0], t["quarters"][-1], cr(t["revenue"]),
            ", net income %s crore" % cr(t["net_income"]) if t.get("net_income") is not None else ""))
    else:
        out.append("Trailing 12 months: not given, the last four quarters are not all there.")
    if res["annual"]:
        out.append("Years: " + "; ".join("FY ending %s revenue %s, net income %s" % (a["year_end"], cr(a.get("revenue")),
                                                                                  cr(a.get("net_income"))) for a in res["annual"]))
    out.append("Check the official results on NSE/BSE (the company's filing) before acting on any figure here.")
    return "\n".join(out)


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Earnings Analyst: an NSE company's reported numbers, quarter by quarter.")
    p.add_argument("symbol")
    p.add_argument("--quarters", type=int, default=8)
    p.add_argument("--offline", help="a saved Yahoo fundamentals-timeseries JSON")
    p.add_argument("--json", action="store_true")
    p.add_argument("--now")
    a = p.parse_args(argv)
    seg, sym = m.parse_symbol(a.symbol)
    if seg != "NSE":
        raise m.TraderError("%s is a commodity: there are no company results. Use /india-news for what moves it." % sym)
    now = m.now_ist(a.now)
    name = sym
    try:
        name = m.resolve(sym, now.date())["name"]
    except m.TraderError:
        pass
    if a.offline:
        doc = m.read_json(a.offline)
    else:
        end = int(now.timestamp()) + 86400
        doc = json.loads(m.http_get(url_for(sym + ".NS", end - 6 * 365 * 86400, end)))
    data = parse(doc)
    if not data["quarterly"] and not data["annual"]:
        raise m.TraderError("Yahoo has no reported numbers for %s.NS" % sym)
    res = analyse(data, a.quarters)
    if a.json:
        print(json.dumps({"symbol": sym, "name": name, **res}, indent=2))
    else:
        print(render(sym, name, res, now.date()))
    return 0


if __name__ == "__main__":
    m.run(main)
