#!/usr/bin/env python3
"""india-exit: the Exit Planner. Sets the stop and the target BEFORE the
entry and writes trader-india/plan.json. You only ever buy.

  exit.py plan                                  the latest trigger (entry.json): midpoint stop, 2R target
  exit.py plan --from CRUDEOILM                 a trigger saved by a watch (trader-india/entries/)
  exit.py plan --from CRUDEOILM --interval 1    ... the 1-minute one, when both fired
  exit.py plan --stop or-mid --target 1R --write
  exit.py plan --stop atr:1.5                   needs the session's bars
  exit.py plan --symbol RELIANCE --entry 1284.10 --or-high 1283.90 --or-low 1269.00
  exit.py show                                  the current trader-india/plan.json

Stops: or-mid (default), or-far (the far side of the range: the low for a
breakout, the high for a put's breakdown; or-low and or-high also work),
price:X, pct:X, atr:K, and for an option prem:X (X% off the premium).
Targets: 2R (default), 1R, 1.5R, ..., price:X. Prices round to the tick,
the stop away from the entry.

Options: the stop and target are set on the UNDERLYING (the stock or index
that triggered) and turned into premiums with Black-Scholes at the
implied volatility of the entry premium, at the entry time. The broker's
stop order sits on the premium. Time decay and a change in volatility move
the premium too, so the underlying levels are a guide, not a promise.
"""

import argparse
import datetime as dt
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(_HERE, "india-core"), os.path.join(_HERE, "..", "india-core")]  # bundled copy first (claude.ai)
import indiacore as m  # noqa: E402

MIN_RISK_PCT = 0.05   # a stop closer than 0.05% of the price will not survive the spread
MIN_RISK_TICKS = 2


def parse_stop(text):
    t = (text or "or-mid").strip().lower()
    if t in ("or-mid", "or-low", "or-high", "or-far"):
        return t, None
    mo = re.match(r"^(price|pct|atr|prem):([0-9]*\.?[0-9]+)$", t)
    if not mo:
        raise m.TraderError('--stop "%s": use or-mid, or-far, price:X, pct:X, atr:K or (options) prem:X' % text)
    return mo.group(1), float(mo.group(2))


def parse_target(text):
    t = (text or "2R").strip().upper()
    mo = re.match(r"^([0-9]*\.?[0-9]+)R$", t)
    if mo:
        r = float(mo.group(1))
        if r <= 0:
            raise m.TraderError("a target of %sR is not past the entry" % mo.group(1))
        return "R", r
    mo = re.match(r"^PRICE:([0-9]*\.?[0-9]+)$", t)
    if mo:
        return "price", float(mo.group(1))
    raise m.TraderError('--target "%s": use 2R, 1R, 1.5R or price:X' % text)


def underlying_levels(e, kind, val, tk, tv, bars, sess):
    """Stop and target on the chart that triggered. direction "up": the stop
    under the entry; "down" (a put's breakdown): the stop above it."""
    tick = float(e.get("tick") or 0.05)
    entry = float(e["price"])
    up = e.get("direction", "up") == "up"
    s = 1 if up else -1
    day = dt.date.fromisoformat(e["date"])
    if kind in ("or-mid", "or-low", "or-high", "or-far"):
        if e.get("or_high") is None or e.get("or_low") is None:
            raise m.TraderError("a %s stop needs the opening range; a level setup needs a stop you name (price:X, pct:X or atr:K)" % kind)
        hi, lo = float(e["or_high"]), float(e["or_low"])
        if kind == "or-mid":
            raw = (hi + lo) / 2.0
            detail = "opening-range midpoint: (%s + %s) / 2 = %s, rounded %s to the tick" % (
                m.px(hi, tick), m.px(lo, tick), ("%.4f" % raw).rstrip("0").rstrip("."), "down" if up else "up")
        else:
            if (kind == "or-low" and not up) or (kind == "or-high" and up):
                raise m.TraderError("--stop %s is on the wrong side for a %s: use or-far" % (kind, "breakout" if up else "breakdown"))
            raw = lo if up else hi
            detail = "opening-range %s" % ("low" if up else "high")
    elif kind == "price":
        raw, detail = val, "your price"
    elif kind == "pct":
        raw, detail = entry * (1 - s * val / 100.0), "%g%% %s the entry" % (val, "under" if up else "over")
    else:  # atr
        if not bars:
            raise m.TraderError("an atr stop needs the session's bars (Upstox, or --offline FILE)")
        upto = [b for b in bars if b[0].date() == day and m.clock(b[0]) < (e.get("trigger_time") or "23:59")
                and b[0] >= m.at(day, sess["open"])]
        a = m.atr(upto, 14)
        if a is None:
            raise m.TraderError("too few bars before the entry for an ATR")
        raw = entry - s * val * a
        detail = "%g x ATR(14) %s on %d bars before the entry%s" % (
            val, m.px(a, tick), len(upto), " (fewer than 15 bars: averaged all of them)" if len(upto) < 15 else "")
    stop = m.to_tick(raw, tick, "down" if up else "up")
    if (stop >= entry) if up else (stop <= entry):
        raise m.TraderError("the stop %s is not %s the entry %s" % (m.px(stop, tick), "under" if up else "over", m.px(entry, tick)))
    risk = round(abs(entry - stop), 6)
    floor = max(entry * MIN_RISK_PCT / 100.0, MIN_RISK_TICKS * tick)
    if risk < floor - 1e-9:
        raise m.TraderError("the stop %s is only %s from the entry: under %s (%g%% of the price or %d ticks), too tight to "
                            "survive the spread. Use a wider stop (or-far, pct:X, atr:K)"
                            % (m.px(stop, tick), m.px(risk, tick), m.px(floor, tick), MIN_RISK_PCT, MIN_RISK_TICKS))
    if tk == "R":
        target = m.to_tick(entry + s * tv * risk, tick, "half")
        trule = "%gR (%g times the risk)" % (tv, tv)
    else:
        target = m.to_tick(tv, tick, "half")
        trule = "your price"
    if (target <= entry) if up else (target >= entry):
        raise m.TraderError("the target %s is not %s the entry %s" % (m.px(target, tick), "above" if up else "below", m.px(entry, tick)))
    return {"entry": entry, "stop": stop, "target": target, "risk": risk, "stop_detail": detail, "target_rule": trule,
            "tick": tick, "direction": "up" if up else "down", "reward_risk": round(abs(target - entry) / risk, 2)}


def make_plan(e, stop_spec, target_spec, cfg, flat_by=None, bars=None, now=None):
    """e: an entry record (from entries/, entry.json or flags). Pure: no
    network. -> the plan dict. Raises TraderError with the reason when it refuses."""
    seg = e["segment"]
    day = dt.date.fromisoformat(e["date"])
    sess, rules = m.seg_rules(cfg, seg, day)
    if rules is None:
        raise m.TraderError("%s is closed on %s (%s)" % (seg, e["date"], sess["why"]))
    opt = e.get("option")
    if e.get("kind") == "index" and not opt:
        raise m.TraderError("%s is an index: it cannot be bought. Trade it through an option: /india-entry %s --option CE (or PE)"
                            % (e["symbol"], e["symbol"]))
    if e.get("direction", "up") == "down" and not opt:
        raise m.TraderError("a breakdown is only planned to buy a put (this pack never sells short)")
    if opt and opt.get("error"):
        raise m.TraderError("the option on this trigger cannot be planned: %s" % opt["error"])
    kind, val = parse_stop(stop_spec)
    tk, tv = parse_target(target_spec)
    fb = flat_by or rules["flat_by"]
    if e.get("trigger_time") and m.hm(e["trigger_time"]) >= m.hm(fb):
        raise m.TraderError("the entry at %s is at or after the flat-by time %s: no time left in the day" % (
            m.say_hm(day, e["trigger_time"]), m.say_hm(day, fb)))
    base = {"date": e["date"], "setup": e.get("setup") or "orb", "interval": e.get("interval") or 5,
            "or_minutes": e.get("or_minutes"), "or_start": e.get("or_start"), "or_high": e.get("or_high"),
            "or_low": e.get("or_low"), "entry_time": e.get("trigger_time"), "entry_bar": e.get("bar_index"),
            "flat_by": fb, "session": {k: sess[k] for k in ("kind", "open", "close")},
            "min_reward_risk": cfg.get("min_reward_risk"), "side": "long", "entry_note": e.get("entry_note")}
    if not opt:
        if kind == "prem":
            raise m.TraderError("prem:X is a stop on an option's premium; this is not an option")
        u = underlying_levels(e, kind, val, tk, tv, bars, sess)
        pv = float(e.get("point_value") or 1)
        return dict(base, symbol=e["symbol"], segment=seg, exchange=e.get("exchange") or seg, name=e.get("name"),
                    contract=e.get("contract"), kite_symbol=e.get("kite_symbol") or e["symbol"], key=e.get("key"),
                    expiry=e.get("expiry"), tick=u["tick"], point_value=pv, lot_size=e.get("lot_size"),
                    qty_unit=e.get("qty_unit") or "shares", unit=e.get("unit") or ("share" if seg == "NSE" else "unit"),
                    entry=u["entry"], stop=u["stop"], stop_rule=kind if kind not in ("price", "pct", "atr") else "%s:%g" % (kind, val),
                    stop_detail=u["stop_detail"], target=u["target"], target_r=tv if tk == "R" else u["reward_risk"],
                    target_rule=u["target_rule"], risk_per_unit=u["risk"], risk_pct=round(u["risk"] / u["entry"] * 100, 2),
                    risk_per_lot=round(u["risk"] * pv, 2), reward_risk=u["reward_risk"])
    # An option bought on the underlying's signal
    typ = opt["type"]
    K = float(opt["strike"])
    otick = float(opt.get("tick") or 0.05)
    lot = float(opt["lot_size"])
    lot = int(lot) if lot == int(lot) else lot
    prem = float(opt["premium"])
    t0 = m.at(day, e["trigger_time"]) if e.get("trigger_time") else (now or m.now_ist())
    T = m.opt_T(t0, opt)
    rf = m.risk_free(cfg)
    fut = bool(opt.get("on_future"))
    S = float(e["price"])
    # An MCX option on another month's future: that future sits a steady gap
    # from the watched one; the levels move by the same amount.
    gap = float(opt["underlying_price"]) - S if opt.get("underlying_price") is not None else 0.0
    iv = opt.get("iv") or m.implied_vol(prem, S + gap, K, T, rf, typ, fut)
    if kind == "prem":
        pstop = m.to_tick(prem * (1 - val / 100.0), otick, "down")
        prisk = prem - pstop
        if tk == "R":
            ptarget = m.to_tick(prem + tv * prisk, otick, "half")
        else:
            raise m.TraderError("with a prem:X stop the target is in R (e.g. 2R) on the premium")
        u = {"entry": S, "direction": e.get("direction"), "tick": float(e.get("tick") or 0.05)}
        if iv:
            us = m.underlying_at(pstop, S + gap, K, T, rf, iv, typ, fut)
            ut = m.underlying_at(ptarget, S + gap, K, T, rf, iv, typ, fut)
            u.update(stop=round(us - gap, 2) if us else None, target=round(ut - gap, 2) if ut else None,
                     stop_detail="where the premium would be %s now" % m.px(pstop, otick), target_rule="where it would be %s now" % m.px(ptarget, otick))
        sdetail = "%g%% off the premium %s" % (val, m.px(prem, otick))
        trule = "%gR on the premium" % tv
        stop_rule = "prem:%g" % val
    else:
        if not iv:
            raise m.TraderError("the entry premium %s is at or under its value if exercised now, so its volatility cannot be read: "
                                "use a stop on the premium, e.g. --stop prem:30" % m.px(prem, otick))
        u = underlying_levels(e, kind, val, tk, tv, bars, sess)
        pstop = m.to_tick(m.bs_price(u["stop"] + gap, K, T, rf, iv, typ, fut), otick, "down")
        ptarget = m.to_tick(m.bs_price(u["target"] + gap, K, T, rf, iv, typ, fut), otick, "half")
        sdetail = "the premium if %s is at %s now (%s); %s at %.1f%% volatility" % (
            e["symbol"], m.px(u["stop"], u["tick"]), u["stop_detail"], "Black-76 (an option on a future)" if fut else "Black-Scholes",
            iv * 100)
        trule = "the premium if %s is at %s now (%s)" % (e["symbol"], m.px(u["target"], u["tick"]), u["target_rule"])
        stop_rule = kind if kind not in ("price", "pct", "atr") else "%s:%g" % (kind, val)
    if pstop >= prem or ptarget <= prem:
        raise m.TraderError("the premium stop %s and target %s do not straddle the entry premium %s" % (
            m.px(pstop, otick), m.px(ptarget, otick), m.px(prem, otick)))
    prisk = round(prem - pstop, 6)
    if prisk < MIN_RISK_TICKS * otick - 1e-9:
        raise m.TraderError("the premium stop is under %d ticks from the entry: too tight" % MIN_RISK_TICKS)
    g = m.greeks(S + gap, K, T, rf, iv, typ, fut) if iv else {}
    oseg = opt.get("segment") or "NFO"
    return dict(base, symbol=opt["symbol"], segment=oseg, exchange=opt.get("exchange") or oseg, name=opt.get("name"),
                contract=opt.get("contract"), kite_symbol=opt.get("kite_symbol") or opt["symbol"], key=opt["key"],
                expiry=opt["expiry"], expiry_time=opt.get("expiry_time"), on_future=fut, lot_desc=opt.get("lot_desc"),
                tick=otick, point_value=lot, lot_size=lot, qty_unit="lots",
                unit=(opt.get("unit") or e.get("unit") or "unit") if oseg == "MCXO" else "share", entry=prem, stop=pstop, stop_rule=stop_rule,
                stop_detail=sdetail, target=ptarget, target_r=round((ptarget - prem) / prisk, 2), target_rule=trule,
                risk_per_unit=prisk, risk_pct=round(prisk / prem * 100, 2), risk_per_lot=round(prisk * lot, 2),
                reward_risk=round((ptarget - prem) / prisk, 2), premium_at_risk_per_lot=round(prem * lot, 2),
                underlying={"symbol": e["symbol"], "segment": e["segment"], "key": e.get("key"), "kind": e.get("kind"),
                            "contract": e.get("contract"), "option_on": opt.get("underlying_contract"), "gap": round(gap, 4),
                            "direction": e.get("direction", "up"), "entry": S, "stop": u.get("stop"), "target": u.get("target"),
                            "tick": float(e.get("tick") or 0.05), "or_high": e.get("or_high"), "or_low": e.get("or_low")},
                option={"type": typ, "strike": K, "iv": round(iv, 4) if iv else None, "delta": round(g["delta"], 3) if g else None,
                        "theta_day": round(g["theta_day"], 2) if g else None, "days_to_expiry": round(T * 365, 2),
                        "volume_today": opt.get("volume_today"), "oi": opt.get("oi"), "premium_stale": opt.get("premium_stale"),
                        "monthly": opt.get("monthly"), "risk_free": rf})


def render(p):
    t = p["tick"]
    day = dt.date.fromisoformat(p["date"])
    seg = p["segment"]
    if seg == "MCXO":
        unit = "per %s of premium (%s a lot of %s)" % (p.get("unit") or "unit", m.inr(p["risk_per_lot"]), p.get("lot_desc") or "?")
    elif seg == "NFO":
        unit = "a share of premium (%s a lot of %s)" % (m.inr(p["risk_per_lot"]), m.group_in(str(p["lot_size"])))
    elif seg == "NSE":
        unit = "a share"
    else:
        unit = "per %s (%s a lot)" % (p.get("unit") or "unit", m.inr(p["risk_per_lot"]))
    u = p.get("underlying")
    lines = ["Exit plan: %s, bought, %s, %s on %s-minute bars" % (
        p["symbol"] + (" (%s)" % p["contract"] if p.get("contract") and not m.is_option_seg(seg) else ""), p["date"],
        ("opening-range %s" % ("breakout" if not u or u["direction"] == "up" else "breakdown of %s" % u["symbol"]))
        if p["setup"] == "orb" else "level breakout", p["interval"])]
    if u:
        ut = u["tick"]
        lines.append("  %s (the signal): entry %s, stop %s, target %s" % (
            u["symbol"], m.px(u["entry"], ut), m.px(u["stop"], ut) if u.get("stop") else "?", m.px(u["target"], ut) if u.get("target") else "?"))
    if p.get("entry_note"):
        when = " (%s)" % p["entry_note"]
    elif p.get("entry_time"):
        when = " at %s (bar %s)" % (m.say_hm(day, p["entry_time"]), p["entry_bar"])
    else:
        when = " (planned ahead)"
    lines.append("  Entry         %s%s" % (m.px(p["entry"], t), when))
    lines.append("  Stop          %s  %s" % (m.px(p["stop"], t), p["stop_detail"]))
    lines.append("  Target        %s  %s" % (m.px(p["target"], t), p["target_rule"]))
    lines.append("  Risk          %s %s (%.2f%% of the entry)" % (m.px(p["risk_per_unit"], t), unit, p["risk_pct"]))
    lines.append("  Reward:risk   %s" % p["reward_risk"])
    lines.append("  Flat by       %s, win or lose: no overnight hold (MIS)" % m.say_hm(day, p["flat_by"]))
    if m.is_option_seg(seg):
        o = p["option"]
        lines.append("  Option        %s%s, %s days to expiry; the whole premium, %s a lot, is the most one lot can lose."
                     % ("implied volatility %.1f%%, delta %.2f, " % (o["iv"] * 100, o["delta"]) if o.get("iv") else "",
                        "time decay about %s a lot a day" % m.inr(abs(o["theta_day"]) * float(p["lot_size"]))
                        if o.get("theta_day") is not None else "",
                        o["days_to_expiry"], m.inr(p["premium_at_risk_per_lot"])))
        lines.append("  The premium also falls with time and with volatility: the stop order sits on the premium, "
                     "so it can fill before %s reaches its stop." % u["symbol"])
    if p.get("min_reward_risk") and p["reward_risk"] < float(p["min_reward_risk"]):
        lines.append("  Note: reward:risk %s is under your minimum %s; /india-risk will block it." % (
            p["reward_risk"], p["min_reward_risk"]))
    lines.append("A stop is a plan, not a guarantee: a gap or a fast market can fill past it.")
    return "\n".join(lines)


def entry_from_flags(a, cfg):
    now = m.now_ist(a.now)
    inst = m.resolve(a.symbol, now.date(), cfg, contract=a.contract)
    return {"symbol": inst["symbol"], "segment": inst["segment"], "exchange": inst["exchange"], "name": inst["name"],
            "contract": inst["contract"], "kite_symbol": inst["kite_symbol"], "key": inst["key"], "kind": inst.get("kind"),
            "expiry": inst["expiry"], "tick": inst["tick"], "point_value": inst["point_value"], "lot_size": inst.get("lot_size"),
            "qty_unit": inst["qty_unit"], "unit": inst["unit"], "date": now.date().isoformat(), "setup": "orb" if a.or_high else "level",
            "interval": 5, "or_high": a.or_high, "or_low": a.or_low, "price": a.entry,
            "trigger_time": a.entry_time, "status": "triggered", "direction": "up"}


def entry_from_saved(sym, interval, today):
    """A trigger saved by /india-entry for this symbol (the latest of today's)."""
    _, s = m.parse_symbol(sym) if not m.parse_option(sym) else ("NFO", sym.upper().replace(" ", ""))
    d = m.path("entries")
    docs = []
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        doc = m.read_json(os.path.join(d, f), None) or {}
        if doc.get("symbol") == s and doc.get("status") == "triggered" and (interval is None or doc.get("interval") == interval):
            docs.append(doc)
    if not docs:
        raise m.TraderError("no saved trigger for %s%s in %s: run /india-entry (check --write, or watch) first" % (
            s, " on %d-minute bars" % interval if interval else "", m.shown(d)))
    docs.sort(key=lambda x: (x.get("date"), x.get("trigger_time")))
    return docs[-1]


def cmd_plan(a, cfg):
    now = m.now_ist(a.now)
    if a.symbol:
        if a.entry is None:
            raise m.TraderError("--symbol needs --entry PRICE")
        e = entry_from_flags(a, cfg)
    else:
        if a.from_sym:
            e = entry_from_saved(a.from_sym, a.interval, now.date())
        else:
            e = m.read_json(m.path("entry.json"), None)
            if not e:
                raise m.TraderError("no %s: run /india-entry first, or give --symbol and --entry" % m.shown(m.path("entry.json")))
        if e.get("status") != "triggered":
            if a.entry is None:
                raise m.TraderError("the entry for %s has not triggered (%s). Plan ahead with --entry PRICE" % (
                    e.get("symbol"), e.get("status")))
            e = dict(e, price=a.entry, trigger_time=None, bar_index=None)
        elif a.entry is not None:  # buying late, or at another price: the signal's time stays, the price is yours
            e = dict(e, price=a.entry, entry_note="your price; the signal was %s at %s" % (
                m.px(e["price"], e.get("tick") or 0.05), m.say_hm(dt.date.fromisoformat(e["date"]), e["trigger_time"])))
        if e.get("date") != now.date().isoformat() and not a.now:
            raise m.TraderError("the saved entry for %s is from %s, not today (%s): check the entry again" % (
                e.get("symbol"), e.get("date"), now.date()))
    bars = None
    if a.stop and a.stop.lower().startswith("atr"):
        inst = m.instrument_for(e["symbol"], e["segment"], dt.date.fromisoformat(e["date"]), cfg, contract=e.get("contract"))
        bars, _ = m.intraday_bars(inst, 5, a.offline)
    p = make_plan(e, a.stop, a.target, cfg, a.flat_by, bars, now)
    p["written_at"] = now.strftime("%Y-%m-%d %H:%M")
    if a.write:
        m.write_json(m.path("plan.json"), p)
    if a.json:
        print(json.dumps(p, indent=2))
    else:
        print(render(p))
        if a.write:
            print("Wrote %s. Next: /india-timemachine to replay it, then /india-budget to size it." % m.shown(m.path("plan.json")))
    return 0


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Exit Planner: stop and target before the entry. You only ever buy.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("plan")
    s.add_argument("--stop", default="or-mid")
    s.add_argument("--target", default="2R")
    s.add_argument("--from", dest="from_sym", help="plan a trigger a watch saved for this symbol (trader-india/entries/)")
    s.add_argument("--interval", type=int, choices=(1, 5), help="with --from: the 1- or 5-minute trigger")
    s.add_argument("--entry", type=float, help="the entry price (plan ahead, or with --symbol)")
    s.add_argument("--symbol")
    s.add_argument("--contract")
    s.add_argument("--or-high", type=float)
    s.add_argument("--or-low", type=float)
    s.add_argument("--entry-time", help="HH:MM IST of the entry, with --symbol")
    s.add_argument("--flat-by", help="HH:MM IST (default from the config)")
    s.add_argument("--now")
    s.add_argument("--offline")
    s.add_argument("--write", action="store_true")
    s.add_argument("--json", action="store_true")
    s.add_argument("--config")
    sh = sub.add_parser("show")
    sh.add_argument("--json", action="store_true")
    sh.add_argument("--config")
    a = p.parse_args(argv)
    cfg = m.load_config(a.config)
    if a.cmd == "show":
        doc = m.read_json(m.path("plan.json"), None)
        if not doc:
            raise m.TraderError("no %s yet: run exit.py plan --write" % m.shown(m.path("plan.json")))
        print(json.dumps(doc, indent=2) if a.json else render(doc))
        return 0
    return cmd_plan(a, cfg)


if __name__ == "__main__":
    m.run(main)
