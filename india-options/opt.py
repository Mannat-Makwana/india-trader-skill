#!/usr/bin/env python3
"""india-options: the Options Desk for NSE stock and index options. It
reads; it never buys or sells anything. This pack only BUYS options.

  opt.py expiries RELIANCE                   the coming expiries, lot size, days left
  opt.py chain RELIANCE                      strikes around the price: premium, volatility, delta, OI (calls and puts)
  opt.py chain NIFTY --expiry next --strikes 4
  opt.py pick RELIANCE --type CE             the contract an entry would buy: premium, Greeks, cost of a lot,
                                             round-trip charges, break-even at expiry
  opt.py pick NIFTY --type PE --strike otm1 --expiry 2026-12-29
  opt.py greeks RELIANCE26DEC1280CE          its implied volatility and Greeks now
  opt.py greeks RELIANCE26DEC1280CE --premium 32.95 --spot 1284.10 --at-spot 1270,1300

Data: Upstox's public NSE F&O instrument file (strikes, expiries, lot
sizes) and its public candles (no login): an option's premium is the close
of its last COMPLETED bar, i.e. its last trade, not the bid or the ask. A
thin strike can be minutes old. Volatility and Greeks are Black-Scholes
(European, no dividends) at the config's risk-free rate (6%): estimates.

Offline (tests, or no network): --offline FILE (the underlying's bars) and
--option-offline FOLDER (SYMBOL.json(.gz) per option).
"""

import argparse
import datetime as dt
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(_HERE, "india-core"), os.path.join(_HERE, "..", "india-core")]  # bundled copy first (claude.ai)
import indiacore as m  # noqa: E402


def underlying(sym, day, cfg):
    inst = m.resolve(sym, day, cfg)
    if inst["segment"] == "NFO":
        raise m.TraderError("%s is an option: name its stock or index (e.g. %s)" % (inst["symbol"], inst.get("underlying")))
    if inst["segment"] == "MCX":
        raise m.TraderError("MCX options are not covered: this desk is for NSE stock and index options")
    if not m.option_rows(inst["symbol"]):
        raise m.TraderError("%s has no NSE options (it is not in the F&O list)" % inst["symbol"])
    return inst


def _step(bars):
    for i in range(1, len(bars)):
        d = (bars[i][0] - bars[i - 1][0]).total_seconds() / 60
        if 0 < d <= 5:
            return int(d)
    return 1


def last_bar(bars, now):
    """The last completed bar today (or, before today's first, the last one of
    the previous session). -> (bar, step) or (None, step)"""
    step = _step(bars)
    done = m.closed_bars([b for b in bars if b[0] <= now], now, step)
    return (done[-1] if done else None), step


def bars_of(inst, now, offline, minutes=1):
    if offline:
        return m.load_offline(offline, inst["symbol"], now.date())
    return m.intraday_bars(inst, minutes, None)[0]


def last_session(inst, now):
    """Outside market hours there are no bars today: the last daily bar
    before today (its close, volume and open interest). -> bar or None"""
    try:
        days = m.daily_bars(inst, 10, now.date())
    except m.TraderError:
        return None
    before = [b for b in days if b[0].date() < now.date()]
    return before[-1] if before else None


def spot_of(inst, now, a):
    if getattr(a, "spot", None):
        return float(a.spot), "your price"
    try:
        bars = bars_of(inst, now, a.offline)
    except m.TraderError:
        if a.offline:
            raise
        bars = []
    b, step = last_bar(bars, now)
    if b:
        return b[4], "close of the %s %d-minute bar" % (m.say(b[0]), step)
    if not a.offline:
        d = last_session(inst, now)
        if d:
            return d[4], "the %s close; no trade yet today" % d[0].strftime("%a %d %b")
    raise m.TraderError("no completed bar for %s yet: give --spot" % inst["symbol"])


def premium_of(oi, now, a):
    """-> {premium, at, stale_minutes, volume_today, oi} or {"error"}"""
    try:
        bars = bars_of(oi, now, a.option_offline)
    except m.TraderError as e:
        if a.option_offline:
            return {"error": str(e)}
        bars = []
    b, step = last_bar(bars, now)
    if not b and not a.option_offline:
        d = last_session(oi, now)
        if d:
            return {"premium": d[4], "at": "the %s close" % d[0].strftime("%a %d %b"),
                    "stale_minutes": 0, "volume_today": 0, "oi": d[6] if len(d) > 6 else None, "prev_day": True,
                    "volume_last_session": d[5]}
    if not b:
        return {"error": "no trade yet"}
    today = [x for x in bars if x[0].date() == now.date() and x[0] <= b[0]]
    end = b[0] + dt.timedelta(minutes=step)
    return {"premium": b[4], "at": m.say(end), "stale_minutes": int((now - end).total_seconds() // 60),
            "volume_today": sum(x[5] for x in today) if b[0].date() == now.date() else 0,
            "oi": b[6] if len(b) > 6 else None, "prev_day": b[0].date() != now.date()}


def analyse(prem, S, oi, now, cfg):
    T = m.years_to_expiry(now, oi["expiry"])
    rf = m.risk_free(cfg)
    typ = oi["option_type"]
    iv = m.implied_vol(prem, S, oi["strike"], T, rf, typ)
    out = {"T_days": round(T * 365, 2), "iv": iv, "intrinsic": max(0.0, S - oi["strike"]) if typ == "CE" else max(0.0, oi["strike"] - S)}
    out["time_value"] = round(prem - out["intrinsic"], 2)
    if iv:
        out.update(m.greeks(S, oi["strike"], T, rf, iv, typ))
    return out


# --------------------------------------------------------------------------

def cmd_expiries(a, cfg, now):
    inst = underlying(a.symbol, now.date(), cfg)
    rows = m.option_rows(inst["symbol"])
    exps = m.expiries(inst["symbol"], now.date())
    pick, note = m.choose_expiry(inst["symbol"], now.date(), cfg)
    lots = sorted({x["lot"] for x in rows})
    print("%s options: lot size %s shares%s." % (inst["symbol"], " or ".join(m.group_in(str(x)) for x in lots),
                                                  " (two lot sizes listed: a revision is under way; check each contract)" if len(lots) > 1 else ""))
    for e in exps[: a.show]:
        mth = any(x["monthly"] for x in rows if x["expiry"] == e)
        n = len({x["strike"] for x in rows if x["expiry"] == e})
        print("  %s %s  %-7s %3d days  %d strikes%s" % (e.isoformat(), e.strftime("%a"), "monthly" if mth else "weekly",
                                                       (e - now.date()).days, n, "   <- near (the default)" if e == pick else ""))
    if note:
        print("Note: %s." % note)
    print("An option expires at 15:30 IST on its day; the near expiry skips any within %s days (options.min_days_to_expiry)." %
          (cfg.get("options") or {}).get("min_days_to_expiry", 2))
    return 0


def cmd_chain(a, cfg, now):
    inst = underlying(a.symbol, now.date(), cfg)
    S, src = spot_of(inst, now, a)
    exp, note = m.choose_expiry(inst["symbol"], now.date(), cfg, a.expiry)
    rows = [x for x in m.option_rows(inst["symbol"]) if x["expiry"] == exp]
    strikes = sorted({x["strike"] for x in rows})
    atm = min(strikes, key=lambda k: (abs(k - S), k))
    i = strikes.index(atm)
    pick = strikes[max(0, i - a.strikes): i + a.strikes + 1]
    by = {(x["strike"], x["type"]): x for x in rows}
    lot = rows[0]["lot"]
    print("%s at %s (%s). Expiry %s (%s, %d days). Lot %s shares.%s" % (
        inst["symbol"], m.px(S, inst["tick"]), src, exp.isoformat(), "monthly" if rows[0]["monthly"] else "weekly",
        (exp - now.date()).days, m.group_in(str(lot)), (" Note: %s." % note) if note else ""))
    out = []
    hdr = "  %-24s %9s %6s %6s %10s | %7s | %9s %6s %6s %10s  %s" % (
        "CALL (CE)", "premium", "vol", "delta", "OI lots", "strike", "premium", "vol", "delta", "OI lots", "PUT (PE)")
    print(hdr)
    for k in pick:
        cells = {}
        for typ in ("CE", "PE"):
            row = by.get((k, typ))
            if not row:
                cells[typ] = None
                continue
            oi = m.option_inst(row, inst["symbol"], now.date())
            if a.no_prices:
                cells[typ] = {"symbol": oi["symbol"]}
                continue
            p = premium_of(oi, now, a)
            if "premium" in p:
                p.update(analyse(p["premium"], S, oi, now, cfg))
            p["symbol"] = oi["symbol"]
            cells[typ] = p
            if not a.option_offline:
                time.sleep(a.pause)

        def fmt(c, tick=0.05):
            if c is None:
                return ("-", "", "", "")
            if "premium" not in c:
                return ("no trade", "", "", "")
            return (m.px(c["premium"], tick) + ("*" if c.get("stale_minutes", 0) > 15 or c.get("prev_day") else ""),
                    "%.1f%%" % (c["iv"] * 100) if c.get("iv") else "?", "%.2f" % c["delta"] if "delta" in c else "?",
                    m.group_in(str(int(c["oi"] / lot))) if c.get("oi") is not None else "?")
        ce, pe = fmt(cells["CE"]), fmt(cells["PE"])
        mark = "<atm" if k == atm else ""
        print("  %-24s %9s %6s %6s %10s | %7s | %9s %6s %6s %10s  %s %s" % (
            (cells["CE"] or {}).get("symbol", ""), ce[0], ce[1], ce[2], ce[3], m.strike_text(k), pe[0], pe[1], pe[2], pe[3],
            (cells["PE"] or {}).get("symbol", ""), mark))
        out.append({"strike": k, "CE": cells["CE"], "PE": cells["PE"]})
    if not a.no_prices:
        print("Premium = the last trade (close of the last completed bar), not the bid or ask. * = more than 15 minutes old "
              "or yesterday's. vol = implied volatility; delta = how much the premium moves for ₹1 on %s. "
              "OI = open interest, in lots." % inst["symbol"])
    if a.json:
        print(json.dumps({"symbol": inst["symbol"], "spot": S, "expiry": exp.isoformat(), "lot": lot, "rows": out},
                         indent=2, default=str))
    return 0


def cmd_pick(a, cfg, now):
    inst = underlying(a.symbol, now.date(), cfg)
    typ = a.type.upper()
    S, src = spot_of(inst, now, a)
    exp, note = m.choose_expiry(inst["symbol"], now.date(), cfg, a.expiry)
    rows = [x for x in m.option_rows(inst["symbol"]) if x["expiry"] == exp and x["type"] == typ]
    k = m.choose_strike(rows, S, typ, a.strike or (cfg.get("options") or {}).get("strike", "atm"))
    oi = m.option_inst([x for x in rows if x["strike"] == k][0], inst["symbol"], now.date())
    return show_option(oi, S, src, now, cfg, a, note)


def show_option(oi, S, src, now, cfg, a, note=None):
    lot = oi["lot_size"]
    t = oi["tick"]
    if getattr(a, "premium", None):
        p = {"premium": float(a.premium), "at": "your price", "stale_minutes": 0}
    else:
        p = premium_of(oi, now, a)
    print("%s: %s" % (oi["symbol"], oi["name"]))
    print("  %s at %s (%s)" % (oi["underlying"], m.px(S, 0.05), src))
    if note:
        print("  Note: %s." % note)
    if "premium" not in p:
        print("  No premium: %s. Too thin to trade, or give --premium." % p.get("error"))
        return 1
    an = analyse(p["premium"], S, oi, now, cfg)
    prem = p["premium"]
    print("  Premium    %s a share (last trade, %s)%s" % (m.px(prem, t), p["at"],
          "  ** %d minutes old: check the bid and ask in Kite" % p["stale_minutes"] if p.get("stale_minutes", 0) > 15 else ""))
    print("  One lot    %s shares x %s = %s, paid in full up front: the most one lot can lose" % (
        m.group_in(str(lot)), m.px(prem, t), m.inr(prem * lot)))
    print("  Inside     intrinsic %s + time value %s (time value melts to zero by expiry)" % (
        m.px(an["intrinsic"], t), m.px(an["time_value"], t)))
    if an.get("iv"):
        print("  Volatility %.1f%% implied; %s days to expiry" % (an["iv"] * 100, an["T_days"]))
        print("  Greeks     delta %.2f (premium moves ~%s a share for ₹1 on %s), theta %s a share a day (%s a lot), "
              "vega %s a share per volatility point, gamma %.4f" % (
                  an["delta"], m.px(abs(an["delta"]), 0.01), oi["underlying"], m.px(an["theta_day"], 0.01),
                  m.inr(an["theta_day"] * lot), m.px(an["vega"], 0.01), an["gamma"]))
    else:
        print("  Volatility: cannot be read (the premium is at or under its value if exercised now: a stale or thin trade)")
    be = oi["strike"] + prem if oi["option_type"] == "CE" else oi["strike"] - prem
    print("  Break-even at expiry: %s %s %s (strike %s %s premium %s)" % (
        oi["underlying"], "above" if oi["option_type"] == "CE" else "below", m.px(be, 0.05), m.strike_text(oi["strike"]),
        "+" if oi["option_type"] == "CE" else "-", m.px(prem, t)))
    ch = m.charges("NFO", prem * lot, prem * lot, cfg)
    print("  Charges    about %s for a round trip of one lot (₹20 + ₹20 brokerage, STT 0.15%% of the sell premium, "
          "exchange, stamp, SEBI, GST)" % m.inr(ch["total"]))
    if p.get("oi") is not None:
        print("  Liquidity  %s lots open interest, %s shares traded %s%s" % (
            m.group_in(str(int(p["oi"] / lot))),
            m.group_in(str(int(p.get("volume_last_session") if p.get("prev_day") else p.get("volume_today") or 0))),
            "in the last session" if p.get("prev_day") else "today",
            "  ** thin" if p["oi"] / lot < float((cfg.get("options") or {}).get("min_oi_lots", 50)) else ""))
    spots = [float(x) for x in (getattr(a, "at_spot", None) or "").split(",") if x.strip()]
    if spots and an.get("iv"):
        T = m.years_to_expiry(now, oi["expiry"])
        rf = m.risk_free(cfg)
        print("  If %s moved now (volatility held at %.1f%%):" % (oi["underlying"], an["iv"] * 100))
        for x in spots:
            v = m.bs_price(x, oi["strike"], T, rf, an["iv"], oi["option_type"])
            print("    at %s: premium ~%s (a change of %s a lot)" % (m.px(x, 0.05), m.px(v, t), m.inr((v - prem) * lot)))
    if oi["expiry"] == now.date().isoformat():
        print("  It EXPIRES TODAY: time decay is fastest now; this pack takes no new option on its expiry day.")
    print("Estimates from Black-Scholes on the last trade. Not advice; buying options loses money for most traders "
          "(SEBI: about 9 in 10 individual F&O traders lost money in FY25).")
    return 0


def cmd_greeks(a, cfg, now):
    oi = m.resolve(a.symbol, now.date(), cfg)
    if oi["segment"] != "NFO":
        raise m.TraderError("%s is not an option: name one like RELIANCE26DEC1280CE or 'NIFTY 25700 CE'" % oi["symbol"])
    u = m.resolve(oi["underlying"], now.date(), cfg)
    S, src = spot_of(u, now, a)
    return show_option(oi, S, src, now, cfg, a)


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Options Desk: NSE stock and index options. Reads only; buys nothing.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("expiries")
    s.add_argument("symbol")
    s.add_argument("--show", type=int, default=8)
    s = sub.add_parser("chain")
    s.add_argument("symbol")
    s.add_argument("--expiry", help="near (default), next or YYYY-MM-DD")
    s.add_argument("--strikes", type=int, default=5, help="strikes each side of the money")
    s.add_argument("--no-prices", action="store_true", help="the contracts only, no candle requests")
    s.add_argument("--pause", type=float, default=0.25)
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("pick")
    s.add_argument("symbol")
    s.add_argument("--type", required=True, choices=("CE", "PE", "ce", "pe"))
    s.add_argument("--strike", help="atm (default), itm1, otm1, ... or a strike price")
    s.add_argument("--expiry")
    s.add_argument("--premium", type=float, help="use this premium, not the last trade")
    s.add_argument("--at-spot", help="premiums if the stock were at these prices, e.g. 1270,1300")
    s = sub.add_parser("greeks")
    s.add_argument("symbol")
    s.add_argument("--premium", type=float)
    s.add_argument("--at-spot")
    for sp in sub.choices.values():
        sp.add_argument("--spot", type=float, help="the stock's or index's price (default: its last completed bar)")
        sp.add_argument("--now")
        sp.add_argument("--offline", help="the underlying's saved bars")
        sp.add_argument("--option-offline", help="a folder of saved option bars")
        sp.add_argument("--config")
    a = p.parse_args(argv)
    cfg = m.load_config(a.config)
    now = m.now_ist(a.now)
    return {"expiries": cmd_expiries, "chain": cmd_chain, "pick": cmd_pick, "greeks": cmd_greeks}[a.cmd](a, cfg, now)


if __name__ == "__main__":
    m.run(main)
