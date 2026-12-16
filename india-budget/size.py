#!/usr/bin/env python3
"""india-budget: sizes the plan to your rules and writes ONE proposed order
(an entry plus its stop-loss order) to trader-india/orders.json.

  size.py                     trader-india/plan.json + trader-india/config.json
  size.py --write             write trader-india/orders.json
  size.py --limit --write     a LIMIT order at the plan's entry
  size.py --limit 1284.50     a LIMIT order at 1284.50

NSE stocks size in whole shares, MCX futures and NSE options in whole lots.
The size is the smallest of four limits: the max loss per trade (risk at
the stop plus the estimated charges of the round trip), the position cap,
the max order and the cash (for MCX: the estimated margin; for an option:
the whole premium, paid up front). Nothing is placed.

Options are bought with a LIMIT order by default (Zerodha blocks market
orders on stock options), a little above the plan's premium so it fills;
the loss is measured from that limit. Kite counts an option's quantity in
shares: lots x lot size. The stop-loss order is SL (NSE takes no SL-M
orders on options).
"""

import argparse
import datetime as dt
import json
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(_HERE, "india-core"), os.path.join(_HERE, "..", "india-core")]  # bundled copy first (claude.ai)
import indiacore as m  # noqa: E402

PRICE_FRESH_MIN = 15


def fresh_price(sym, now):
    doc = m.read_json(m.path("prices.json"), None) or {}
    rec = (doc.get("prices") or {}).get(sym)
    if not rec:
        return None, None
    try:
        t = m.parse_ist(rec["at"])
    except (KeyError, m.TraderError):
        return None, "the saved price has no time"
    age = (now - t).total_seconds() / 60.0
    if age < 0 or age > PRICE_FRESH_MIN:
        return None, "the saved price (%s at %s) is %.0f minutes old, not used" % (rec.get("price"), rec.get("at"), age)
    return float(rec["price"]), None


def cash_available(cfg):
    pf = m.read_json(m.path("portfolio.json"), None)
    if pf and pf.get("cash") is not None:
        return float(pf["cash"]), "trader-india/portfolio.json"
    return None, None


def max_by_loss(seg, entry, stop, pv, cap_loss, cfg, hard_cap=10 ** 7):
    """Largest q with q x risk (+ charges of the round trip at the stop) <= cap."""
    risk = (entry - stop) * pv
    if risk <= 0:
        return 0
    q = int(math.floor(cap_loss / risk + 1e-9))
    q = min(q, hard_cap)
    if not cfg.get("include_charges", True):
        return max(0, q)
    while q > 0:
        c = m.charges(seg, q * entry * pv, q * stop * pv, cfg)["total"]
        if q * risk + c <= cap_loss + 1e-9:
            return q
        q -= 1
    return 0


def size(plan, cfg, now, limit=None, limit_given=False):
    """-> (order or None, report dict). Pure apart from reading prices/portfolio."""
    seg = plan["segment"]
    tick = plan["tick"]
    pv = float(plan.get("point_value") or 1)
    sym = plan["symbol"]
    rep = {"symbol": sym, "segment": seg, "warnings": [], "refused": None}
    if plan.get("side", "long") != "long":
        rep["refused"] = "this pack plans longs only"
        return None, rep
    if plan["date"] != now.date().isoformat():
        rep["refused"] = "the plan is for %s, not today (%s): make a new one with /india-exit" % (plan["date"], now.date())
        return None, rep
    if sym in [str(x).upper() for x in cfg.get("blocked") or []]:
        rep["refused"] = "%s is on your blocked list" % sym
        return None, rep
    stop, target = float(plan["stop"]), float(plan["target"])
    oc = cfg.get("options") or {}
    is_opt = m.is_option_seg(seg)
    if is_opt and not limit_given and str(oc.get("order_type", "LIMIT")).upper() == "LIMIT":
        limit_given = True
        limit = m.to_tick(float(plan["entry"]) * (1 + float(oc.get("limit_buffer_pct", 1.0)) / 100.0), tick, "up")
        rep["warnings"].append("an option is bought with a LIMIT order: %s, %g%% over the plan's premium %s so it fills; "
                               "the loss below is measured from it" % (m.px(limit, tick), float(oc.get("limit_buffer_pct", 1.0)),
                                                                       m.px(plan["entry"], tick)))
    if limit_given:
        entry = float(limit) if limit is not None else float(plan["entry"])
        entry = m.to_tick(entry, tick, "half")
        rep["entry_from"] = "your limit price"
    else:
        entry = float(plan["entry"])
        rep["entry_from"] = "the plan's entry"
        fp, why = fresh_price(sym, now)
        if why:
            rep["warnings"].append(why)
        if fp is not None and fp > entry:
            entry = fp
            rep["entry_from"] = "a fresh price from trader-india/prices.json, above the plan's entry"
    rep["entry"] = entry
    if stop >= entry:
        rep["refused"] = "the stop %s is not under the entry %s" % (m.px(stop, tick), m.px(entry, tick))
        return None, rep
    if target <= entry:
        rep["refused"] = "the target %s is not above the entry %s: the move already happened" % (m.px(target, tick), m.px(entry, tick))
        return None, rep
    risk = entry - stop
    rr = round((target - entry) / risk, 2)
    rep.update(risk_per_unit=round(risk, 6), reward_risk=rr)
    if rr < float(cfg.get("min_reward_risk") or 0):
        rep["refused"] = "reward:risk %.2f is under your minimum %s (from %s, target %s, stop %s)" % (
            rr, cfg.get("min_reward_risk"), m.px(entry, tick), m.px(target, tick), m.px(stop, tick))
        return None, rep
    capital = float(cfg["capital_inr"])
    buffer = capital * float(cfg.get("cash_buffer_pct") or 0) / 100.0
    max_loss = float(cfg["max_loss_per_trade_inr"])
    cash, cash_src = cash_available(cfg)
    if is_opt:
        need_one = entry * pv  # the whole premium of a lot, paid up front
        unit = "lot"
    elif seg == "NSE":
        lev = 1.0
        if cfg.get("allow_margin"):
            lev = 5.0
            rep["warnings"].append("allow_margin is on: sized at 5x MIS leverage (20% margin). Check your broker's figure")
        need_one = entry / lev
        unit = "share"
    else:
        mp = float((cfg.get("mcx") or {}).get("margin_pct_estimate", 15))
        need_one = entry * pv * mp / 100.0
        unit = "lot"
        rep["warnings"].append("MCX margin is an estimate (%g%% of the contract value, %s a lot). The real SPAN + exposure "
                               "margin changes daily: check Kite's margin calculator" % (mp, m.inr(need_one, 0)))
    limits = {}
    limits["max loss"] = max_by_loss(seg, entry, stop, pv, max_loss, cfg)
    limits["position cap"] = int(math.floor(capital * float(cfg["max_position_pct"]) / 100.0 / need_one + 1e-9))
    limits["max order"] = int(math.floor(float(cfg["max_order_inr"]) / need_one + 1e-9))
    room = capital - buffer
    if cash is not None:
        room = min(room, cash - buffer)
    limits["margin" if seg == "MCX" else "cash"] = max(0, int(math.floor(room / need_one + 1e-9)))
    qty = min(limits.values())
    decider = min(limits, key=lambda k: (limits[k], list(limits).index(k)))
    rep.update(limits=limits, qty=qty, decided_by=decider, unit=unit, need_one=need_one, cash_source=cash_src)
    if qty <= 0:
        one = (entry - stop) * pv
        c1 = m.charges(seg, entry * pv, stop * pv, cfg)["total"] if cfg.get("include_charges", True) else 0
        if limits["max loss"] == 0:
            rep["refused"] = "one %s risks %s at the stop (+%s charges), more than your %s max loss per trade" % (
                unit, m.inr(one), m.inr(c1), m.inr(max_loss, 0))
        else:
            rep["refused"] = "zero %ss: the %s limit allows none" % (unit, decider)
        return None, rep
    value = qty * entry * pv
    ch = m.charges(seg, value, qty * stop * pv, cfg)
    loss_at_stop = round(qty * risk * pv, 2)
    rep.update(value=round(value, 2), loss_at_stop=loss_at_stop, charges=ch,
               max_loss_total=round(loss_at_stop + (ch["total"] if cfg.get("include_charges", True) else 0), 2),
               margin_est=round(qty * need_one, 2) if seg == "MCX" else None)
    if seg == "NSE" and value < float(cfg.get("min_order_inr") or 0):
        rep["refused"] = "the order is %s, under your minimum order %s" % (m.inr(value), m.inr(cfg["min_order_inr"], 0))
        return None, rep
    product = cfg.get("product") or "MIS"
    order_type = "LIMIT" if limit_given else "MARKET"
    kqty = qty * m.kite_lot(seg, plan.get("lot_size"))  # Kite: NSE options in shares, MCX (futures and options) in lots
    kite = {"variety": "regular", "exchange": plan.get("exchange") or seg, "tradingsymbol": plan.get("kite_symbol") or sym,
            "transaction_type": "BUY", "quantity": kqty, "product": product, "order_type": order_type, "validity": "DAY"}
    if order_type == "LIMIT":
        kite["price"] = entry
    stop_type = "SL" if is_opt else (cfg.get("stop_order") or "SL").upper()
    kstop = {"variety": "regular", "exchange": kite["exchange"], "tradingsymbol": kite["tradingsymbol"],
             "transaction_type": "SELL", "quantity": kqty, "product": product, "order_type": stop_type,
             "trigger_price": stop, "validity": "DAY"}
    if stop_type == "SL":
        buf = float(oc.get("stop_limit_buffer_pct", 5.0)) if is_opt else float(cfg.get("stop_limit_buffer_pct") or 0.5)
        kstop["price"] = max(tick, m.to_tick(stop * (1 - buf / 100.0), tick, "down"))
    why = "%s on %s: %d %s%s, bound by your %s (%s)" % (
        "opening-range breakout" if plan.get("setup") == "orb" else "level breakout", sym, qty, unit,
        "" if qty == 1 else "s", decider_words(decider, cfg),
        "%d x %s = %s at the stop%s" % (qty, m.px(risk * pv, 0.01), m.inr(loss_at_stop),
                                         ", +%s charges" % m.inr(ch["total"]) if cfg.get("include_charges", True) else ""))
    if is_opt:
        o = plan.get("option") or {}
        rep["warnings"].append("the most %d lot%s can lose is the whole premium, %s, if the stop does not fill (a gap, a halt, "
                               "a market that runs through it)" % (qty, "" if qty == 1 else "s", m.inr(qty * entry * pv)))
        if plan.get("expiry") == now.date().isoformat():
            rep["warnings"].append("it expires TODAY: time decay is fastest now and the premium can go to zero by %s" % (
                m.say_hm(now.date(), plan.get("expiry_time") or "15:30")))
        if seg == "MCXO":
            rep["warnings"].append("an MCX option is on a future: %s. Kite's quantity counts lots" % (
                (plan.get("underlying") or {}).get("option_on") or "check which one in Kite"))
    order = {
        "symbol": sym, "segment": seg, "exchange": kite["exchange"], "tradingsymbol": kite["tradingsymbol"],
        "contract": plan.get("contract"), "lot_size": plan.get("lot_size"), "expiry": plan.get("expiry"),
        "side": "buy", "qty": qty, "qty_unit": plan.get("qty_unit") or ("shares" if seg == "NSE" else "lots"),
        "order_type": order_type, "limit_price": entry if order_type == "LIMIT" else None, "product": product,
        "stop": stop, "target": target, "kite": kite, "kite_stop": kstop, "why": why,
        "plan": {"date": plan["date"], "entry": entry, "plan_entry": plan["entry"], "stop": stop, "target": target,
                 "risk_per_unit": round(risk, 6), "point_value": pv, "max_loss": loss_at_stop,
                 "charges_est": ch["total"], "setup": plan.get("setup"), "entry_time": plan.get("entry_time"),
                 "flat_by": plan.get("flat_by"), "tick": tick, "margin_est": rep["margin_est"]},
    }
    if is_opt:
        o = plan.get("option") or {}
        order.update(on_future=plan.get("on_future", False), expiry_time=plan.get("expiry_time"), lot_desc=plan.get("lot_desc"))
        order["option"] = {"type": o.get("type"), "strike": o.get("strike"), "underlying": (plan.get("underlying") or {}).get("symbol"),
                           "volume_today": o.get("volume_today"), "oi": o.get("oi"), "premium_stale": o.get("premium_stale")}
    return order, rep


def decider_words(k, cfg):
    return {"max loss": "%s max loss per trade" % m.inr(cfg["max_loss_per_trade_inr"], 0),
            "position cap": "%s%% position cap" % cfg["max_position_pct"],
            "max order": "%s max order" % m.inr(cfg["max_order_inr"], 0),
            "cash": "cash after the %s%% buffer%s" % (cfg.get("cash_buffer_pct"), ""),
            "margin": "margin room after the %s%% buffer" % cfg.get("cash_buffer_pct")}[k]


def render(order, rep, plan, cfg):
    tick = plan["tick"]
    seg = rep["segment"]
    lines = ["Sizing %s (%s) from %s: entry %s, stop %s, target %s, risk %s a %s%s." % (
        rep["symbol"], {"NSE": "NSE", "NFO": "NSE option, lot %s" % m.group_in(str(plan.get("lot_size"))),
                        "MCXO": "MCX option, lot %s" % plan.get("lot_desc")}.get(seg, plan.get("contract")),
        rep.get("entry_from"), m.px(rep["entry"], tick), m.px(plan["stop"], tick),
        m.px(plan["target"], tick), m.px(rep.get("risk_per_unit", 0), tick),
        "share" if seg in ("NSE", "NFO") else (plan.get("unit") or "unit"),
        "" if seg == "NSE" else " (%s a lot)" % m.inr(rep.get("risk_per_unit", 0) * float(plan.get("point_value") or 1)))]
    if rep.get("limits"):
        lines.append("  %-14s %s" % ("limit", "%ss" % rep["unit"]))
        for k, v in rep["limits"].items():
            lines.append("  %-14s %d%s" % (k, v, "   <- decides it" if k == rep["decided_by"] else ""))
    for w in rep["warnings"]:
        lines.append("Note: " + w + ".")
    if rep["refused"]:
        lines.append("NO ORDER: " + rep["refused"] + ".")
        return "\n".join(lines)
    ch = rep["charges"]
    lines.append("%d %s%s = %s%s. Loss at the stop %s, plus about %s charges (brokerage %s, %s %s, GST %s, other %s) = %s." % (
        rep["qty"], rep["unit"], "" if rep["qty"] == 1 else "s", m.inr(rep["value"]),
        " contract value (estimated margin %s)" % m.inr(rep["margin_est"], 0) if seg == "MCX" else
        " of premium (%s shares)" % m.group_in(str(rep["qty"] * int(plan.get("lot_size") or 1))) if seg == "NFO" else
        " of premium" if seg == "MCXO" else "",
        m.inr(rep["loss_at_stop"]), m.inr(ch["total"]), m.inr(ch["brokerage"]), "STT" if "stt" in ch else "CTT",
        m.inr(ch.get("stt", ch.get("ctt", 0))), m.inr(ch["gst"]), m.inr(ch["exchange_txn"] + ch["stamp"] + ch["sebi"]),
        m.inr(rep["max_loss_total"])))
    lines.append("A stop is an order, not a promise: in a fast market it can fill below the stop.")
    lines.append("Proposed (not placed): %s %d %s %s, %s%s, %s; then a stop-loss %s sell, trigger %s%s." % (
        order["kite"]["transaction_type"], order["qty"], order["qty_unit"], order["tradingsymbol"], order["order_type"],
        " at %s" % m.px(order["limit_price"], tick) if order.get("limit_price") else "",
        order["product"], order["kite_stop"]["order_type"], m.px(order["stop"], tick),
        ", limit %s" % m.px(order["kite_stop"]["price"], tick) if "price" in order["kite_stop"] else ""))
    return "\n".join(lines)


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Budget Manager: size the plan, write one proposed order.")
    p.add_argument("--limit", nargs="?", const="__plan__", help="a LIMIT order (at the plan's entry, or at the price given)")
    p.add_argument("--write", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--now")
    p.add_argument("--config")
    a = p.parse_args(argv)
    cfg = m.load_config(a.config)
    plan = m.read_json(m.path("plan.json"), None)
    if not plan:
        raise m.TraderError("no %s: run /india-exit first" % m.shown(m.path("plan.json")))
    now = m.now_ist(a.now)
    limit_given = a.limit is not None
    limit = None if a.limit in (None, "__plan__") else float(a.limit)
    order, rep = size(plan, cfg, now, limit, limit_given)
    if a.json:
        print(json.dumps({"order": order, "report": rep}, indent=2, default=str))
    else:
        if cfg.get("_source", "").startswith("defaults"):
            print("Using the default rules: %s. Copy india-budget/config.example.json to trader-india/config.json "
                  "and set your own." % cfg["_source"][len("defaults ("):-1])
        print(render(order, rep, plan, cfg))
    if order and a.write:
        m.write_json(m.path("orders.json"), {"created": now.strftime("%Y-%m-%d %H:%M"), "source": "india-budget",
                                             "orders": [order]})
        if not a.json:
            print("Wrote %s. Next: /india-risk checks it." % m.shown(m.path("orders.json")))
    return 0 if order else 1


if __name__ == "__main__":
    m.run(main)
