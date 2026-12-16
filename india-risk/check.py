#!/usr/bin/env python3
"""india-risk: the Risk Manager. Checks every proposed order against your
limits before it can reach the broker. PASS or BLOCK, with the reason, and
records the verdicts (with each order's fingerprint) in
trader-india/state/risk.json for india-broker.

  check.py                          trader-india/ files; writes the verdicts
  check.py --json
  check.py --no-write               look without recording
  check.py --now "2026-12-11 09:41" pin the clock (IST)

An ENTRY opens or adds to a position. An EXIT only reduces what you hold:
getting out is always allowed, so an exit is checked for format, asset and
short sales only, and every other rule becomes a warning for it.
"""

import argparse
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "india-core"))
import indiacore as m  # noqa: E402

OPTION_RE = re.compile(r"\d{2,}(CE|PE)$")
PRICE_FRESH_MIN = 15


def today_log(now):
    log = m.read_json(m.path("state", "broker.json"), None) or {}
    day = now.date().isoformat()
    return [e for e in log.get("events", []) if str(e.get("at", "")).startswith(day)]


def portfolio(cfg):
    pf = m.read_json(m.path("portfolio.json"), None)
    if pf is None:
        return {"cash": float(cfg["capital_inr"]), "positions": {}, "_fresh": True}
    pf.setdefault("positions", {})
    pf.setdefault("cash", float(cfg["capital_inr"]))
    return pf


def fresh_price(sym, now):
    doc = m.read_json(m.path("prices.json"), None) or {}
    rec = (doc.get("prices") or {}).get(sym)
    if not rec:
        return None, None
    try:
        age = (now - m.parse_ist(rec["at"])).total_seconds() / 60.0
    except (KeyError, m.TraderError):
        return None, "a saved price for %s has no time; not used" % sym
    if age < 0 or age > PRICE_FRESH_MIN:
        return None, "the saved %s price is %.0f minutes old; not used" % (sym, age)
    return float(rec["price"]), None


def check_orders(orders, cfg, now, pf, log):
    """-> list of verdict dicts, in file order, as if each passed order filled."""
    placed_entries = [e for e in log if e.get("type") in ("placed", "paper") and e.get("kind") == "entry"]
    placed_orders = [e for e in log if e.get("type") in ("placed", "paper")]
    day_loss = sum(float(e.get("max_loss") or 0) for e in placed_entries)
    trades = len(placed_entries)
    n_orders = len(placed_orders)
    placed_keys = {(e.get("symbol"), e.get("side")) for e in placed_entries}
    held = {k: int(v.get("qty", 0)) for k, v in (pf.get("positions") or {}).items()}
    cash = float(pf.get("cash", cfg["capital_inr"]))
    capital = float(cfg["capital_inr"])
    buffer = capital * float(cfg.get("cash_buffer_pct") or 0) / 100.0
    seen = set()
    out = []
    for i, o in enumerate(orders, 1):
        blocks, warns = [], []
        sym = str(o.get("symbol") or "").upper()
        seg = o.get("segment")
        side = o.get("side")
        qty = o.get("qty")
        plan = o.get("plan") or {}
        pv = float(plan.get("point_value") or 1)
        tick = float(plan.get("tick") or 0.05)
        # format
        if not sym:
            blocks.append("format: no symbol")
        if side not in ("buy", "sell"):
            blocks.append("format: side must be buy or sell")
        if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
            blocks.append("format: the quantity must be a whole number above zero (shares, or lots for MCX)")
            qty = 0
        ot = o.get("order_type")
        if ot not in ("MARKET", "LIMIT"):
            blocks.append("format: order type must be MARKET or LIMIT")
        if ot == "LIMIT" and not o.get("limit_price"):
            blocks.append("format: a LIMIT order needs a limit price")
        k = o.get("kite") or {}
        if not k:
            blocks.append("format: no kite order to send")
        else:
            want_tt = "BUY" if side == "buy" else "SELL"
            if k.get("transaction_type") != want_tt or k.get("quantity") != qty or k.get("order_type") != ot:
                blocks.append("format: the kite order does not match the order (side, quantity or type)")
            if k.get("product") not in ("MIS", "NRML", "CNC"):
                blocks.append("format: product must be MIS, NRML or CNC")
            if k.get("product") == "CNC" and seg == "MCX":
                blocks.append("format: CNC is for NSE delivery; MCX futures use MIS or NRML")
        ks = o.get("kite_stop")
        if ks:
            if ks.get("transaction_type") != "SELL" or ks.get("quantity") != qty:
                blocks.append("format: the stop-loss order must SELL the same quantity")
            if ks.get("order_type") not in ("SL", "SL-M"):
                blocks.append("format: the stop-loss order must be SL or SL-M")
            elif ks.get("order_type") == "SL" and not (ks.get("price") and ks["price"] <= ks.get("trigger_price", 0)):
                blocks.append("format: an SL sell needs a limit price at or under its trigger")
        # asset
        if seg not in ("NSE", "MCX"):
            blocks.append("asset: only NSE stocks and MCX futures")
        elif seg == "MCX" and sym not in m.COMMODITIES:
            blocks.append("asset: %s is not a supported non-agri MCX future" % sym)
        if OPTION_RE.search(str(o.get("tradingsymbol") or "")) and not cfg.get("allow_options"):
            blocks.append("asset: options are off (allow_options false)")
        # entry or exit
        have = held.get(sym, 0)
        if side == "sell" and qty > have:
            kind = "entry"
            if not cfg.get("allow_short"):
                blocks.append("short: selling %d with %d held would go short (allow_short false)" % (qty, have))
        else:
            kind = "exit" if side == "sell" else "entry"
        soft = warns if kind == "exit" else blocks
        # the entry price it measures risk from
        stop = o.get("stop") if o.get("stop") is not None else plan.get("stop")
        target = o.get("target") if o.get("target") is not None else plan.get("target")
        if ot == "LIMIT" and o.get("limit_price"):
            entry, entry_from = float(o["limit_price"]), "the limit price"
        else:
            entry, entry_from = float(plan.get("entry") or 0), "the plan's entry"
            fp, why = fresh_price(sym, now)
            if why:
                warns.append(why)
            if fp is not None and fp > entry:
                entry, entry_from = fp, "a fresh price, above the plan's entry"
        info = {"entry": entry, "entry_from": entry_from, "stop": stop, "target": target}
        if kind == "entry":
            if sym in [str(x).upper() for x in cfg.get("blocked") or []]:
                soft.append("blocked: %s is on your blocked list" % sym)
            value = qty * entry * pv
            need = value if seg == "NSE" else value * float((cfg.get("mcx") or {}).get("margin_pct_estimate", 15)) / 100.0
            if seg == "NSE" and cfg.get("allow_margin"):
                need = value / 5.0
            info.update(value=round(value, 2), cash_needed=round(need, 2))
            if seg == "NSE" and value < float(cfg.get("min_order_inr") or 0):
                soft.append("size: %s is under your minimum order %s" % (m.inr(value), m.inr(cfg["min_order_inr"], 0)))
            if need > float(cfg["max_order_inr"]):
                soft.append("size: %s %s is over your max order %s" % (
                    m.inr(need), "order" if seg == "NSE" else "estimated margin", m.inr(cfg["max_order_inr"], 0)))
            cur = held.get(sym, 0) * entry * pv * (1 if seg == "NSE" else need / value if value else 0)
            if cur + need > capital * float(cfg["max_position_pct"]) / 100.0 + 1e-6:
                soft.append("position: %s would be %s, over %s%% of %s" % (
                    sym, m.inr(cur + need), cfg["max_position_pct"], m.inr(capital, 0)))
            if cash - need < buffer - 1e-6:
                soft.append("cash: it needs %s and would leave %s, under your %s cash buffer%s" % (
                    m.inr(need), m.inr(cash - need), m.inr(buffer, 0), "" if cfg.get("allow_margin") else " (no margin)"))
            if stop is None:
                if cfg.get("require_stop", True):
                    soft.append("stop: no stop (require_stop is on)")
            else:
                stop = float(stop)
                if stop >= entry:
                    soft.append("stop: the stop %s is not under the entry %s" % (m.px(stop, tick), m.px(entry, tick)))
                else:
                    if not ks:
                        warns.append("the stop lives only in the plan: no stop-loss order goes to the broker")
                    risk = entry - stop
                    loss = qty * risk * pv
                    ch = m.charges(seg, value, qty * stop * pv, cfg)["total"] if cfg.get("include_charges", True) else 0.0
                    total = loss + ch
                    info.update(risk_per_unit=round(risk, 6), max_loss=round(loss, 2), charges_est=ch, max_loss_total=round(total, 2))
                    if total > float(cfg["max_loss_per_trade_inr"]) + 1e-6:
                        soft.append("loss: %d x %s x %s = %s at the stop%s, over your %s max loss per trade" % (
                            qty, m.px(risk, tick), m.group_in("%g" % pv), m.inr(loss),
                            " + %s charges = %s" % (m.inr(ch), m.inr(total)) if ch else "", m.inr(cfg["max_loss_per_trade_inr"], 0)))
                    if target is not None:
                        rr = (float(target) - entry) / risk
                        info["reward_risk"] = round(rr, 2)
                        if rr < float(cfg.get("min_reward_risk") or 0) - 1e-9:
                            soft.append("reward:risk: %.2f is under your minimum %s" % (rr, cfg.get("min_reward_risk")))
                    if day_loss + total > float(cfg["max_daily_loss_inr"]) + 1e-6:
                        soft.append("daily loss: %s already at risk today + %s = %s, over your %s daily limit" % (
                            m.inr(day_loss), m.inr(total), m.inr(day_loss + total), m.inr(cfg["max_daily_loss_inr"], 0)))
            if trades >= int(cfg["max_trades_per_day"]):
                soft.append("trades: %d of %d trades already placed today" % (trades, cfg["max_trades_per_day"]))
            # window
            if seg in ("NSE", "MCX"):
                s, rules = m.seg_rules(cfg, seg, now.date())
                if s.get("note"):
                    warns.append(s["note"])
                if rules is None:
                    soft.append("window: %s is closed today (%s)" % (seg, s["why"]))
                else:
                    t = m.clock(now)
                    a_, b_ = rules["no_entries_before"], rules["no_entries_after"]
                    if a_ and m.hm(t) < m.hm(a_):
                        soft.append("window: no new %s entries before %s IST (now %s)" % (seg, a_, t))
                    elif b_ and m.hm(t) > m.hm(b_):
                        soft.append("window: no new %s entries after %s IST (now %s)" % (seg, b_, t))
                    if s["kind"] == "evening":
                        warns.append("MCX is in its evening-only session today (%s)" % s["why"])
            key = (sym, side)
            if key in seen or key in placed_keys:
                soft.append("duplicate: a %s of %s is already %s today" % (side, sym, "in this batch" if key in seen else "placed"))
            seen.add(key)
            if n_orders >= int(cfg["max_orders_per_day"]):
                soft.append("daily limit: %d of %d orders already placed today" % (n_orders, cfg["max_orders_per_day"]))
        else:
            s, rules = m.seg_rules(cfg, seg, now.date()) if seg in ("NSE", "MCX") else ({}, None)
            if rules is None and seg in ("NSE", "MCX"):
                warns.append("%s is closed today (%s): the exit cannot fill until it opens" % (seg, s.get("why")))
        if not cfg.get("paper", True):
            warns.append("LIVE account: paper is false in your config")
        if plan.get("date") and plan["date"] != now.date().isoformat() and kind == "entry":
            blocks.append("stale: the order's plan is for %s, not today" % plan["date"])
        verdict = "BLOCK" if blocks else "PASS"
        if verdict == "PASS":
            if kind == "entry":
                day_loss += float(info.get("max_loss_total") or 0)
                trades += 1
                cash -= float(info.get("cash_needed") or 0)
                held[sym] = held.get(sym, 0) + qty
            else:
                held[sym] = have - qty
            n_orders += 1
        out.append({"index": i, "symbol": sym, "segment": seg, "side": side, "qty": qty, "kind": kind,
                    "verdict": verdict, "blocks": blocks, "warnings": warns, "info": info,
                    "fingerprint": m.order_fingerprint(o), "day_loss_after": round(day_loss, 2),
                    "trades_after": trades, "cash_after": round(cash, 2)})
    return out


def render(vs, cfg, now, pf):
    lines = []
    for v in vs:
        inf = v["info"]
        unit = "shares" if v["segment"] == "NSE" else "lots"
        lines.append("%-5s #%d %s %s %d %s, %s" % (v["verdict"], v["index"], v["side"], v["symbol"], v["qty"], unit, v["kind"]))
        if v["kind"] == "entry" and inf.get("stop") is not None:
            lines.append("          entry %s (%s), stop %s, target %s" % (
                m.group_in("%.2f" % inf["entry"]), inf["entry_from"], m.group_in("%.2f" % float(inf["stop"])),
                m.group_in("%.2f" % float(inf["target"])) if inf.get("target") is not None else "none"))
            if "max_loss" in inf:
                lines.append("          max loss %s at the stop + %s charges = %s (limit %s), reward:risk %s (min %s)" % (
                    m.inr(inf["max_loss"]), m.inr(inf["charges_est"]), m.inr(inf["max_loss_total"]),
                    m.inr(cfg["max_loss_per_trade_inr"], 0), inf.get("reward_risk"), cfg.get("min_reward_risk")))
        for b in v["blocks"]:
            lines.append("        - " + b)
        for w in v["warnings"]:
            lines.append("        ! " + w)
    p = sum(1 for v in vs if v["verdict"] == "PASS")
    b = len(vs) - p
    last = vs[-1] if vs else None
    lines.append("")
    lines.append("%d passed, %d blocked at %s IST. Today after the passed orders: %d of %s trades, %s of %s daily loss. "
                 "Cash after: %s (%s account)." % (
                     p, b, now.strftime("%Y-%m-%d %H:%M"), last["trades_after"] if last else 0, cfg["max_trades_per_day"],
                     m.inr(last["day_loss_after"] if last else 0), m.inr(cfg["max_daily_loss_inr"], 0),
                     m.inr(last["cash_after"] if last else pf["cash"]), "paper" if cfg.get("paper", True) else "LIVE"))
    lines.append("A PASS only means the order may be shown to you. It is not a yes.")
    return "\n".join(lines)


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Risk Manager: PASS or BLOCK every proposed order.")
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--now")
    p.add_argument("--config")
    a = p.parse_args(argv)
    cfg = m.load_config(a.config)
    now = m.now_ist(a.now)
    doc = m.read_json(m.path("orders.json"), None)
    if not doc or not doc.get("orders"):
        raise m.TraderError("no orders in %s: run /india-budget first" % m.shown(m.path("orders.json")))
    pf = portfolio(cfg)
    vs = check_orders(doc["orders"], cfg, now, pf, today_log(now))
    if not a.no_write:
        m.write_json(m.path("state", "risk.json"), {"date": now.date().isoformat(), "checked_at": now.strftime("%Y-%m-%d %H:%M"),
                                                    "verdicts": vs})
    if a.json:
        print(json.dumps(vs, indent=2))
    else:
        print(render(vs, cfg, now, pf))
    return 0 if all(v["verdict"] == "PASS" for v in vs) else 1


if __name__ == "__main__":
    m.run(main)
