#!/usr/bin/env python3
"""india-broker: the Order Executor's bookkeeping. It never talks to a
broker. It renders tickets, checks that a reply is a real yes for that one
order, records paper fills, builds the flatten ticket and keeps the log in
trader-india/state/broker.json.

  ticket.py show                                   every ticket, READY or not
  ticket.py approve --index 1 --reply "yes"        record the user's yes, word for word
  ticket.py paper --index 1 [--price 1284.20]      paper mode: record a simulated fill
  ticket.py result --index 1 --leg entry --status placed --broker-id 2512110001 --filled-qty 55 --filled-price 1284.20
                                                   (--filled-qty as Kite reports it: shares for an option, lots for MCX)
  ticket.py fill --symbol RELIANCE --side sell --qty 55 --price 1299.50
  ticket.py flatten --symbol RELIANCE --qty 55     a MARKET sell to get out by flat-by
  ticket.py log

A live order needs three separate gates, every time: india-risk passed this
exact order today (matched by fingerprint), the user typed an explicit yes
for this one ticket, and the user clicked Allow once on Claude's own card
for each place_order call (the Kite order tools set to "Needs approval").
"""

import argparse
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(_HERE, "india-core"), os.path.join(_HERE, "..", "india-core")]  # bundled copy first (claude.ai)
import indiacore as m  # noqa: E402

YES_WORDS = {"yes", "y", "haan", "ha", "han", "confirm", "confirmed"}
NOT_ONE = re.compile(r"\b(all|every|everything|both|each|any)\b")
NEGATIVE = re.compile(r"\b(no|not|don'?t|do not|cancel|stop|wait|nahi|nahin|na)\b")


def load_log():
    return m.read_json(m.path("state", "broker.json"), None) or {"events": []}


def save_log(log):
    m.write_json(m.path("state", "broker.json"), log)


def log_event(ev, now):
    log = load_log()
    ev = dict(ev, at=now.strftime("%Y-%m-%d %H:%M:%S"))
    log["events"].append(ev)
    save_log(log)
    return ev


def orders_doc():
    doc = m.read_json(m.path("orders.json"), None)
    if not doc or not doc.get("orders"):
        raise m.TraderError("no orders in %s: run /india-budget (or ticket.py flatten) first" % m.shown(m.path("orders.json")))
    return doc


def status_of(order, idx, now):
    """READY / NOT READY / BLOCKED from today's risk verdicts."""
    risk = m.read_json(m.path("state", "risk.json"), None) or {}
    fp = m.order_fingerprint(order)
    if risk.get("date") != now.date().isoformat():
        return "NOT READY", "no india-risk check today: run /india-risk", None
    for v in risk.get("verdicts", []):
        if v.get("fingerprint") == fp:
            if v["verdict"] == "PASS":
                return "READY", "india-risk PASS at %s, waiting for your yes" % risk.get("checked_at", "?")[11:], v
            return "BLOCKED", "india-risk BLOCK: " + "; ".join(v.get("blocks") or []), v
    return "NOT READY", "this exact order was not checked (it changed since): run /india-risk again", None


def approvals(now):
    return [e for e in load_log()["events"] if e.get("type") == "yes" and str(e.get("at", "")).startswith(now.date().isoformat())]


def render_ticket(order, idx, total, cfg, now):
    st, why, v = status_of(order, idx, now)
    tick = float((order.get("plan") or {}).get("tick") or 0.05)
    paper = cfg.get("paper", True)
    unit = order.get("qty_unit") or ("shares" if order["segment"] == "NSE" else "lots")
    acct = "PAPER (simulated: no broker call)" if paper else "LIVE account, Zerodha Kite"
    lines = ["ORDER %d of %d, %s" % (idx, total, acct)]
    if order["segment"] == "NFO":
        where = " (NSE option, %s shares a lot = %s shares)" % (m.group_in(str(order.get("lot_size"))),
                                                                m.group_in(str(order["qty"] * int(order.get("lot_size") or 1))))
    elif order["segment"] == "MCXO":
        where = " (MCX option, a lot is %s; ₹1 on the premium is %s a lot)" % (
            order.get("lot_desc") or "?", m.inr(float(order.get("lot_size") or 1), 0))
    else:
        where = " (%s)" % order["contract"] if order.get("contract") else " (NSE)"
    lines.append("  %s %d %s %s%s, %s, %s, good for today" % (
        order["side"].upper(), order["qty"], unit, order["tradingsymbol"], where, order["order_type"] +
        (" at %s" % m.px(order["limit_price"], tick) if order.get("limit_price") else ""), order.get("product", "MIS")))
    ks = order.get("kite_stop")
    plan = order.get("plan") or {}
    if ks:
        lines.append("  then, once it fills: stop-loss %s SELL %d, trigger %s%s" % (
            ks["order_type"], ks["quantity"], m.px(ks["trigger_price"], tick),
            ", limit %s" % m.px(ks["price"], tick) if ks.get("price") else ""))
    if order.get("target"):
        lines.append("  target %s: watched by /india-alerts (Kite has no bracket orders; you exit with a new ticket)" % m.px(order["target"], tick))
    if plan.get("max_loss") is not None:
        lines.append("  max loss about %s if the stop fills at %s, plus about %s charges (it can fill worse in a fast market)" % (
            m.inr(plan["max_loss"]), m.px(order["stop"], tick), m.inr(plan.get("charges_est") or 0)))
    if plan.get("margin_est"):
        lines.append("  estimated margin %s (check Kite's margin calculator)" % m.inr(plan["margin_est"], 0))
    if order.get("why"):
        lines.append("  why: " + order["why"])
    if plan.get("flat_by"):
        lines.append("  flat by %s (MIS: your broker may square it off on its own a little later)" % m.say_hm(now.date(), plan["flat_by"]))
    lines.append("  %s: %s" % (st, why))
    if st == "READY":
        if paper:
            lines.append("  On your yes: ticket.py paper --index %d records a simulated fill. Nothing goes to a broker." % idx)
        else:
            lines.append("  On your yes, Claude calls place_order with exactly:")
            lines.append("    " + json.dumps(order["kite"]))
            if ks:
                lines.append("  and, after the fill, place_order again with exactly:")
                lines.append("    " + json.dumps(ks))
            if order["segment"] in ("MCX", "MCXO"):
                lines.append("  MCX: confirm the tradingsymbol and that Kite's quantity counts lots with search_instruments first.")
            if order["segment"] == "NFO":
                lines.append("  NFO: confirm the tradingsymbol with search_instruments first; Kite's quantity for an option "
                             "counts shares (%d lots x %s)." % (order["qty"], m.group_in(str(order.get("lot_size")))))
    return "\n".join(lines), st


def is_explicit_yes(reply, order, idx):
    """A yes for this one order: starts with yes (or haan), no 'all/both',
    no negation, and any symbol or number it names belongs to this order."""
    r = str(reply or "").strip().lower().replace("₹", " ")
    r = re.sub(r"(?<=\d),(?=\d)", "", r)            # 1,284.10 -> 1284.10
    r = re.sub(r"(?<!\d)\.|\.(?!\d)|[,!?;:]", " ", r)  # punctuation, but keep a decimal point
    r = " ".join(r.split())
    if not r:
        return False, "the reply is empty"
    words = r.split()
    if words[0] not in YES_WORDS:
        return False, 'the reply does not start with an explicit "yes"'
    if NOT_ONE.search(r):
        return False, "a yes must be for one order at a time, not all of them"
    if NEGATIVE.search(" ".join(words[1:])):
        return False, "the reply also says no, wait or cancel"
    ok_syms = {order["symbol"].lower(), str(order.get("tradingsymbol", "")).lower()}
    ok_nums = {str(idx), str(order["qty"])}
    for tok in words[1:]:
        if re.fullmatch(r"\d+(\.\d+)?", tok):
            if tok not in ok_nums and not _price_like(tok, order):
                return False, "the reply names %s, which is not this order's number, quantity or price" % tok
        elif re.fullmatch(r"[a-z][a-z0-9&\-]{2,}", tok) and tok not in ok_syms and (
                tok.upper() in _known_symbols() or (m.parse_option(tok.upper()) and re.search(r"\d", tok))):
            return False, "the reply names %s, a different symbol" % tok.upper()
    return True, "explicit yes"


def _price_like(tok, order):
    v = float(tok)
    p = order.get("plan") or {}
    return any(abs(v - float(x)) < 1e-6 for x in (p.get("entry"), order.get("stop"), order.get("target"), order.get("limit_price"))
               if x is not None)


def _known_symbols():
    try:
        return set(m.instruments("NSE").keys()) | set(m.COMMODITIES)
    except m.TraderError:
        return set(m.COMMODITIES)


def portfolio(cfg):
    pf = m.read_json(m.path("portfolio.json"), None)
    if pf is None:
        pf = {"cash": float(cfg["capital_inr"]), "positions": {}, "note": "paper ledger: cash moves by the trade value "
              "(NSE) or by margin and price change (MCX); charges are not deducted"}
    pf.setdefault("positions", {})
    return pf


def book_result(pf, seg, pos, qty, price, mult, cfg, day):
    """A sell that closes shares bought earlier: the profit or loss, net of
    estimated charges, added to the day's result (pf["realized"][day])."""
    q = min(qty, pos["qty"])
    if not day or q <= 0:
        return
    buy_v, sell_v = pos["avg"] * q * mult, price * q * mult
    ch = m.charges(seg, buy_v, sell_v, cfg)["total"]
    days = pf.setdefault("realized", {})
    r = days.setdefault(day, {"gross": 0.0, "charges": 0.0, "net": 0.0, "closed": 0})
    r["gross"] = round(r["gross"] + sell_v - buy_v, 2)
    r["charges"] = round(r["charges"] + ch, 2)
    r["net"] = round(r["gross"] - r["charges"], 2)
    r["closed"] += 1
    for old in sorted(days)[:-30]:
        days.pop(old)


def day_line(pf, day):
    r = (pf.get("realized") or {}).get(day)
    if not r:
        return ""
    return "Today so far: %s net (%s before about %s of charges), %d closed." % (
        m.inr(r["net"]), m.inr(r["gross"]), m.inr(r["charges"]), r["closed"])


def apply_fill(pf, sym, seg, side, qty, price, pv, cfg, day=None):
    pos = pf["positions"].get(sym) or {"qty": 0, "avg": 0.0, "segment": seg, "point_value": pv, "margin": 0.0}
    mp = float((cfg.get("mcx") or {}).get("margin_pct_estimate", 15)) / 100.0
    paid = seg == "NSE" or m.is_option_seg(seg)  # shares and option premiums are paid in full
    mult = pv if m.is_option_seg(seg) else 1     # an option: lots x (rupees a lot per ₹1) x premium
    if side == "buy":
        newq = pos["qty"] + qty
        pos["avg"] = (pos["avg"] * pos["qty"] + price * qty) / newq if newq else 0.0
        if paid:
            pf["cash"] -= qty * price * mult
        else:
            mg = qty * price * pv * mp
            pos["margin"] = pos.get("margin", 0.0) + mg
            pf["cash"] -= mg
        pos["qty"] = newq
    else:
        book_result(pf, seg, pos, qty, price, pv if seg != "NSE" else 1, cfg, day)
        if paid:
            pf["cash"] += qty * price * mult
        else:
            frac = qty / float(pos["qty"]) if pos["qty"] else 1.0
            mg = pos.get("margin", 0.0) * frac
            pos["margin"] = pos.get("margin", 0.0) - mg
            pf["cash"] += mg + (price - pos["avg"]) * qty * pv
        pos["qty"] -= qty
    pf["cash"] = round(pf["cash"], 2)
    if pos["qty"] == 0:
        pf["positions"].pop(sym, None)
    else:
        pf["positions"][sym] = pos
    return pf


def cmd_show(a, cfg, now):
    doc = orders_doc()
    out, ready = [], 0
    for i, o in enumerate(doc["orders"], 1):
        text, st = render_ticket(o, i, len(doc["orders"]), cfg, now)
        out.append(text)
        ready += st == "READY"
    print("\n\n".join(out))
    print("\nShow ONE ticket and ask: \"Place this order? Reply yes or no.\" One order per question.")
    return 0 if ready else 1


def pick(doc, idx):
    if idx < 1 or idx > len(doc["orders"]):
        raise m.TraderError("there is no order %d (there are %d)" % (idx, len(doc["orders"])))
    return doc["orders"][idx - 1]


def cmd_approve(a, cfg, now):
    doc = orders_doc()
    o = pick(doc, a.index)
    st, why, v = status_of(o, a.index, now)
    if st != "READY":
        print("Not recorded: order %d is %s (%s)." % (a.index, st, why))
        return 1
    ok, reason = is_explicit_yes(a.reply, o, a.index)
    if not ok:
        log_event({"type": "not-a-yes", "index": a.index, "symbol": o["symbol"], "reply": a.reply, "reason": reason}, now)
        print("Not recorded: %s. Ask again: \"Place order %d, %s %d %s? Reply yes or no.\"" % (
            reason, a.index, o["side"], o["qty"], o["tradingsymbol"]))
        return 1
    fp = m.order_fingerprint(o)
    log_event({"type": "yes", "index": a.index, "symbol": o["symbol"], "side": o["side"], "qty": o["qty"],
               "fingerprint": fp, "reply": a.reply, "kind": (v or {}).get("kind", "entry")}, now)
    if cfg.get("paper", True):
        print("Recorded your yes for order %d (%s %d %s). PAPER: record the simulated fill with ticket.py paper --index %d."
              % (a.index, o["side"], o["qty"], o["tradingsymbol"], a.index))
    else:
        print("Recorded your yes for order %d. Claude now calls place_order with exactly:\n  %s\nClaude's card asks once more: "
              "Allow once or Deny." % (a.index, json.dumps(o["kite"])))
    return 0


def has_yes(o, idx, now):
    fp = m.order_fingerprint(o)
    used = [e for e in load_log()["events"] if e.get("fingerprint") == fp and e.get("type") in ("placed", "paper")
            and e.get("leg", "entry") == "entry" and str(e.get("at", "")).startswith(now.date().isoformat())]
    yes = [e for e in approvals(now) if e.get("fingerprint") == fp]
    return bool(yes) and len(used) < len(yes)


def cmd_paper(a, cfg, now):
    if not cfg.get("paper", True):
        raise m.TraderError("paper is false in your config: this is a live account, use result after the broker call")
    doc = orders_doc()
    o = pick(doc, a.index)
    if not has_yes(o, a.index, now):
        print("Not recorded: there is no unused yes for order %d today." % a.index)
        return 1
    st, why, v = status_of(o, a.index, now)
    plan = o.get("plan") or {}
    price = a.price if a.price is not None else (o.get("limit_price") or plan.get("entry"))
    pv = float(plan.get("point_value") or 1)
    pf = apply_fill(portfolio(cfg), o["symbol"], o["segment"], o["side"], o["qty"], float(price), pv, cfg,
                    now.date().isoformat())
    pf["updated"] = now.strftime("%Y-%m-%d %H:%M")
    m.write_json(m.path("portfolio.json"), pf)
    kind = (v or {}).get("kind", "entry" if o["side"] == "buy" else "exit")
    log_event({"type": "paper", "leg": "entry", "index": a.index, "symbol": o["symbol"], "segment": o["segment"],
               "side": o["side"], "qty": o["qty"], "price": float(price), "fingerprint": m.order_fingerprint(o), "kind": kind,
               "max_loss": (v or {}).get("info", {}).get("max_loss_total", plan.get("max_loss")),
               "stop": o.get("stop"), "target": o.get("target")}, now)
    print("PAPER fill recorded: %s %d %s at %s. Cash now %s (paper). Stop %s and target %s are watched by /india-alerts."
          % (o["side"], o["qty"], o["tradingsymbol"], m.px(price, plan.get("tick") or 0.05), m.inr(pf["cash"]),
             m.px(o["stop"], plan.get("tick") or 0.05) if o.get("stop") else "none",
             m.px(o["target"], plan.get("tick") or 0.05) if o.get("target") else "none"))
    if o["side"] == "sell" and day_line(pf, now.date().isoformat()):
        print(day_line(pf, now.date().isoformat()))
    return 0


def cmd_result(a, cfg, now):
    doc = orders_doc()
    o = pick(doc, a.index)
    if a.status == "placed" and a.leg == "entry" and not has_yes(o, a.index, now):
        print("Not recorded: there is no unused yes for order %d today. An order placed without a yes is a problem: "
              "say so to the user." % a.index)
        return 1
    st, why, v = status_of(o, a.index, now)
    plan = o.get("plan") or {}
    ev = {"type": a.status, "leg": a.leg, "index": a.index, "symbol": o["symbol"], "segment": o["segment"],
          "side": o["side"] if a.leg == "entry" else "sell", "qty": o["qty"], "broker_id": a.broker_id, "note": a.note,
          "fingerprint": m.order_fingerprint(o), "kind": (v or {}).get("kind", "entry") if a.leg == "entry" else "stop-order",
          "max_loss": (v or {}).get("info", {}).get("max_loss_total", plan.get("max_loss")) if a.leg == "entry" else None}
    if a.filled_qty:
        ev.update(filled_qty=a.filled_qty, filled_price=a.filled_price)
        fq = int(a.filled_qty)
        if o["segment"] == "NFO":  # Kite reports an NSE option's quantity in shares (MCX: lots already)
            lot = int(o.get("lot_size") or 1)
            if fq % lot:
                raise m.TraderError("%d shares is not a whole number of %s-share lots: check the fill in Kite" % (fq, lot))
            fq //= lot
        pf = apply_fill(portfolio(cfg), o["symbol"], o["segment"], ev["side"], fq, float(a.filled_price),
                        float(plan.get("point_value") or 1), cfg, now.date().isoformat())
        if ev["side"] == "sell" and day_line(pf, now.date().isoformat()):
            print(day_line(pf, now.date().isoformat()))
        pf["updated"] = now.strftime("%Y-%m-%d %H:%M")
        m.write_json(m.path("portfolio.json"), pf)
    log_event(ev, now)
    print("Recorded: order %d %s leg %s%s." % (a.index, a.leg, a.status, " (%s)" % a.broker_id if a.broker_id else ""))
    if a.status == "failed":
        print("A failed order is not retried without a new /india-risk check and a new yes.")
    if a.status == "placed" and a.leg == "entry" and o.get("kite_stop") and not cfg.get("paper", True):
        print("Next: place the stop-loss order (Allow once on the card):\n  %s" % json.dumps(o["kite_stop"]))
    return 0


def cmd_fill(a, cfg, now):
    seg, sym = m.parse_symbol(a.symbol)
    pf = portfolio(cfg)
    pos = pf["positions"].get(sym)
    pv = float(pos.get("point_value", 1)) if pos else 1.0
    if a.side == "sell" and (not pos or pos["qty"] < a.qty):
        raise m.TraderError("you hold %d %s; a sell of %d would go short" % (pos["qty"] if pos else 0, sym, a.qty))
    pf = apply_fill(pf, sym, pos["segment"] if pos else seg, a.side, a.qty, a.price, pv, cfg, now.date().isoformat())
    pf["updated"] = now.strftime("%Y-%m-%d %H:%M")
    m.write_json(m.path("portfolio.json"), pf)
    log_event({"type": "fill", "symbol": sym, "side": a.side, "qty": a.qty, "price": a.price, "kind": "exit" if a.side == "sell" else "entry",
               "note": a.note}, now)
    print("Recorded fill: %s %d %s at %s. Cash now %s." % (a.side, a.qty, sym, a.price, m.inr(pf["cash"])))
    if a.side == "sell" and day_line(pf, now.date().isoformat()):
        print(day_line(pf, now.date().isoformat()))
    return 0


def cmd_flatten(a, cfg, now):
    seg, sym = m.parse_symbol(a.symbol)
    pf = portfolio(cfg)
    pos = pf["positions"].get(sym)
    qty = a.qty if a.qty else (pos or {}).get("qty", 0)
    if qty <= 0:
        raise m.TraderError("nothing to flatten: no %s position in trader-india/portfolio.json (give --qty from the broker's positions)" % sym)
    inst = m.instrument_for(sym, seg, now.date(), cfg, contract=a.contract)
    lot = m.kite_lot(seg, inst.get("lot_size"))
    otype, lim = "MARKET", None
    if m.is_option_seg(seg):  # no market orders on options: a limit well under the last price, so it fills
        last = a.price
        if last is None:
            raise m.TraderError("an option is sold with a LIMIT order: give --price (its last price; the limit goes 5%% under it)")
        otype, lim = "LIMIT", max(inst["tick"], m.to_tick(float(last) * 0.95, inst["tick"], "down"))
    kite = {"variety": "regular", "exchange": inst["exchange"], "tradingsymbol": inst["kite_symbol"], "transaction_type": "SELL",
            "quantity": int(qty) * lot, "product": cfg.get("product") or "MIS", "order_type": otype, "validity": "DAY"}
    if lim is not None:
        kite["price"] = lim
    order = {"symbol": sym, "segment": seg, "exchange": inst["exchange"], "tradingsymbol": inst["kite_symbol"],
             "contract": inst.get("contract"), "lot_size": inst.get("lot_size"), "side": "sell", "qty": int(qty), "qty_unit": inst["qty_unit"],
             "order_type": otype, "limit_price": lim, "product": kite["product"], "stop": None, "target": None,
             "kite": kite, "kite_stop": None, "why": "flatten: close %d %s by the flat-by time, win or lose" % (qty, sym),
             "plan": {"date": now.date().isoformat(), "tick": inst["tick"], "point_value": inst["point_value"]}}
    m.write_json(m.path("orders.json"), {"created": now.strftime("%Y-%m-%d %H:%M"), "source": "india-broker flatten",
                                         "orders": [order]})
    print("Wrote a %s sell of %d %s %s to %s. Next: /india-risk (an exit is never blocked by day limits), then show the "
          "ticket and get the user's yes." % (otype if lim is None else "LIMIT (at %s)" % m.px(lim, inst["tick"]), qty,
                                              inst["qty_unit"] if seg != "NSE" else "shares", inst["kite_symbol"], m.shown(m.path("orders.json"))))
    if not cfg.get("paper", True):
        print("Before placing it: cancel the open stop-loss order for %s (get_orders, then cancel_order with its id), "
              "or the stop could sell the same shares again." % sym)
    return 0


def cmd_log(a, cfg, now):
    ev = load_log()["events"]
    day = now.date().isoformat()
    todays = [e for e in ev if str(e.get("at", "")).startswith(day)] if not a.all else ev
    if not todays:
        print("Nothing logged %s." % ("yet" if a.all else "today"))
        return 0
    for e in todays:
        print("%s  %-9s %s %s %s%s" % (e["at"], e["type"], e.get("side", ""), e.get("qty", ""), e.get("symbol", ""),
                                       "  max loss %s" % m.inr(e["max_loss"]) if e.get("max_loss") else ""))
    return 0


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Order Executor bookkeeping: tickets, yeses, fills. Never calls a broker.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    s = sub.add_parser("approve")
    s.add_argument("--index", type=int, required=True)
    s.add_argument("--reply", required=True, help="the user's reply, word for word")
    s = sub.add_parser("paper")
    s.add_argument("--index", type=int, required=True)
    s.add_argument("--price", type=float)
    s = sub.add_parser("result")
    s.add_argument("--index", type=int, required=True)
    s.add_argument("--leg", choices=("entry", "stop"), default="entry")
    s.add_argument("--status", choices=("placed", "denied", "failed"), required=True)
    s.add_argument("--broker-id")
    s.add_argument("--filled-qty", type=int)
    s.add_argument("--filled-price", type=float)
    s.add_argument("--note")
    s = sub.add_parser("fill")
    s.add_argument("--symbol", required=True)
    s.add_argument("--side", choices=("buy", "sell"), required=True)
    s.add_argument("--qty", type=int, required=True)
    s.add_argument("--price", type=float, required=True)
    s.add_argument("--note")
    s = sub.add_parser("flatten")
    s.add_argument("--symbol", required=True)
    s.add_argument("--qty", type=int, help="shares (NSE) or lots (MCX, options)")
    s.add_argument("--contract")
    s.add_argument("--price", type=float, help="an option's last price: it is sold with a limit 5%% under it")
    s = sub.add_parser("log")
    s.add_argument("--all", action="store_true")
    for sp in sub.choices.values():
        sp.add_argument("--now")
        sp.add_argument("--config")
    a = p.parse_args(argv)
    cfg = m.load_config(a.config)
    now = m.now_ist(a.now)
    return {"show": cmd_show, "approve": cmd_approve, "paper": cmd_paper, "result": cmd_result, "fill": cmd_fill,
            "flatten": cmd_flatten, "log": cmd_log}[a.cmd](a, cfg, now)


if __name__ == "__main__":
    m.run(main)
