#!/usr/bin/env python3
"""india-exit: the Exit Planner. Sets the stop and the target BEFORE the
entry and writes trader-india/plan.json. Long side only.

  exit.py plan                                  entry.json: midpoint stop, 2R target
  exit.py plan --stop or-mid --target 1R --write
  exit.py plan --stop atr:1.5                   needs the session's bars
  exit.py plan --symbol RELIANCE --entry 1284.10 --or-high 1283.90 --or-low 1269.00
  exit.py show                                  the current trader-india/plan.json

Stops: or-mid (default), or-low, price:X, pct:X, atr:K. Targets: 2R
(default), 1R, 1.5R, ..., price:X. Prices round to the instrument's tick:
the stop down (away from the entry), the target half up.
"""

import argparse
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "india-core"))
import indiacore as m  # noqa: E402

MIN_RISK_PCT = 0.05   # a stop closer than 0.05% of the price will not survive the spread
MIN_RISK_TICKS = 2


def parse_stop(text):
    t = (text or "or-mid").strip().lower()
    if t in ("or-mid", "or-low"):
        return t, None
    mo = re.match(r"^(price|pct|atr):([0-9]*\.?[0-9]+)$", t)
    if not mo:
        raise m.TraderError('--stop "%s": use or-mid, or-low, price:X, pct:X or atr:K' % text)
    return mo.group(1), float(mo.group(2))


def parse_target(text):
    t = (text or "2R").strip().upper()
    mo = re.match(r"^([0-9]*\.?[0-9]+)R$", t)
    if mo:
        r = float(mo.group(1))
        if r <= 0:
            raise m.TraderError("a target of %sR is not above the entry" % mo.group(1))
        return "R", r
    mo = re.match(r"^PRICE:([0-9]*\.?[0-9]+)$", t)
    if mo:
        return "price", float(mo.group(1))
    raise m.TraderError('--target "%s": use 2R, 1R, 1.5R or price:X' % text)


def make_plan(e, stop_spec, target_spec, cfg, flat_by=None, bars=None):
    """e: an entry record (from entry.json or flags). Pure: no network.
    -> the plan dict. Raises TraderError with the reason when it refuses."""
    tick = float(e.get("tick") or 0.05)
    entry = float(e["price"])
    seg = e["segment"]
    day = dt.date.fromisoformat(e["date"])
    sess, rules = m.seg_rules(cfg, seg, day)
    if rules is None:
        raise m.TraderError("%s is closed on %s (%s)" % (seg, e["date"], sess["why"]))
    kind, val = parse_stop(stop_spec)
    detail = ""
    if kind in ("or-mid", "or-low"):
        if e.get("or_high") is None or e.get("or_low") is None:
            raise m.TraderError("a %s stop needs the opening range; a level setup needs a stop you name (price:X, pct:X or atr:K)" % kind)
        hi, lo = float(e["or_high"]), float(e["or_low"])
        if kind == "or-mid":
            raw = (hi + lo) / 2.0
            detail = "opening-range midpoint: (%s + %s) / 2 = %s, rounded down to the tick" % (
                m.px(hi, tick), m.px(lo, tick), ("%.4f" % raw).rstrip("0").rstrip("."))
        else:
            raw = lo
            detail = "opening-range low"
    elif kind == "price":
        raw, detail = val, "your price"
    elif kind == "pct":
        raw, detail = entry * (1 - val / 100.0), "%g%% under the entry" % val
    else:  # atr
        if not bars:
            raise m.TraderError("an atr stop needs the session's bars (Upstox, or --offline FILE)")
        upto = [b for b in bars if b[0].date() == day and m.clock(b[0]) < (e.get("trigger_time") or "23:59")
                and b[0] >= m.at(day, sess["open"])]
        a = m.atr(upto, 14)
        if a is None:
            raise m.TraderError("too few bars before the entry for an ATR")
        raw = entry - val * a
        detail = "%g x ATR(14) %s on %d bars before the entry%s" % (
            val, m.px(a, tick), len(upto), " (fewer than 15 bars: averaged all of them)" if len(upto) < 15 else "")
    stop = m.to_tick(raw, tick, "down")
    if stop >= entry:
        raise m.TraderError("the stop %s is at or above the entry %s: for a long the stop goes under the entry"
                            % (m.px(stop, tick), m.px(entry, tick)))
    risk = round(entry - stop, 6)
    floor = max(entry * MIN_RISK_PCT / 100.0, MIN_RISK_TICKS * tick)
    if risk < floor - 1e-9:
        raise m.TraderError("the stop %s is only %s under the entry: under %s (%g%% of the price or %d ticks), too tight to "
                            "survive the spread. Use a wider stop (or-low, pct:X, atr:K)"
                            % (m.px(stop, tick), m.px(risk, tick), m.px(floor, tick), MIN_RISK_PCT, MIN_RISK_TICKS))
    tk, tv = parse_target(target_spec)
    if tk == "R":
        target = m.to_tick(entry + tv * risk, tick, "half")
        trule = "%gR (%g times the risk)" % (tv, tv)
    else:
        target = m.to_tick(tv, tick, "half")
        trule = "your price"
    if target <= entry:
        raise m.TraderError("the target %s is at or below the entry %s" % (m.px(target, tick), m.px(entry, tick)))
    rr = round((target - entry) / risk, 2)
    fb = flat_by or rules["flat_by"]
    if e.get("trigger_time") and m.hm(e["trigger_time"]) >= m.hm(fb):
        raise m.TraderError("the entry at %s is at or after the flat-by time %s: no time left in the day" % (e["trigger_time"], fb))
    pv = float(e.get("point_value") or 1)
    plan = {
        "symbol": e["symbol"], "segment": seg, "exchange": e.get("exchange") or seg, "name": e.get("name"),
        "contract": e.get("contract"), "kite_symbol": e.get("kite_symbol") or e["symbol"], "key": e.get("key"),
        "expiry": e.get("expiry"), "tick": tick, "point_value": pv, "qty_unit": e.get("qty_unit") or "shares",
        "unit": e.get("unit") or ("share" if seg == "NSE" else "unit"),
        "date": e["date"], "side": "long", "setup": e.get("setup") or "orb", "interval": e.get("interval") or 5,
        "or_minutes": e.get("or_minutes"), "or_start": e.get("or_start"), "or_high": e.get("or_high"),
        "or_low": e.get("or_low"), "entry": entry, "entry_time": e.get("trigger_time"), "entry_bar": e.get("bar_index"),
        "stop": stop, "stop_rule": kind if kind not in ("price", "pct", "atr") else "%s:%g" % (kind, val),
        "stop_detail": detail, "target": target, "target_r": tv if tk == "R" else rr, "target_rule": trule,
        "risk_per_unit": risk, "risk_pct": round(risk / entry * 100, 2), "risk_per_lot": round(risk * pv, 2),
        "reward_risk": rr, "flat_by": fb, "session": {k: sess[k] for k in ("kind", "open", "close")},
        "min_reward_risk": cfg.get("min_reward_risk"),
    }
    return plan


def render(p):
    t = p["tick"]
    unit = "a share" if p["segment"] == "NSE" else "per %s (%s a lot)" % (p.get("unit") or "unit", m.inr(p["risk_per_lot"]))
    lines = ["Exit plan: %s long, %s, %s on %s-minute bars" % (
        p["symbol"] + (" " + p["contract"] if p.get("contract") else ""), p["date"],
        "opening-range breakout" if p["setup"] == "orb" else "level breakout", p["interval"])]
    lines.append("  Entry         %s%s" % (m.px(p["entry"], t), " at %s IST (bar %s)" % (p["entry_time"], p["entry_bar"])
                                         if p.get("entry_time") else " (planned ahead)"))
    lines.append("  Stop          %s  %s" % (m.px(p["stop"], t), p["stop_detail"]))
    lines.append("  Target        %s  %s" % (m.px(p["target"], t), p["target_rule"]))
    lines.append("  Risk          %s %s (%.2f%% of the entry)" % (m.px(p["risk_per_unit"], t), unit, p["risk_pct"]))
    lines.append("  Reward:risk   %s" % p["reward_risk"])
    lines.append("  Flat by       %s IST, win or lose: no overnight hold (MIS)" % p["flat_by"])
    if p.get("min_reward_risk") and p["reward_risk"] < float(p["min_reward_risk"]):
        lines.append("  Note: reward:risk %s is under your minimum %s; /india-risk will block it." % (
            p["reward_risk"], p["min_reward_risk"]))
    lines.append("A stop is a plan, not a guarantee: a gap or a fast market can fill past it.")
    return "\n".join(lines)


def entry_from_flags(a, cfg):
    now = m.now_ist(a.now)
    inst = m.resolve(a.symbol, now.date(), cfg, contract=a.contract)
    return {"symbol": inst["symbol"], "segment": inst["segment"], "exchange": inst["exchange"], "name": inst["name"],
            "contract": inst["contract"], "kite_symbol": inst["kite_symbol"], "key": inst["key"],
            "expiry": inst["expiry"], "tick": inst["tick"], "point_value": inst["point_value"],
            "qty_unit": inst["qty_unit"], "unit": inst["unit"], "date": now.date().isoformat(), "setup": "orb" if a.or_high else "level",
            "interval": 5, "or_high": a.or_high, "or_low": a.or_low, "price": a.entry,
            "trigger_time": a.entry_time, "status": "triggered"}


def cmd_plan(a, cfg):
    if a.symbol:
        if a.entry is None:
            raise m.TraderError("--symbol needs --entry PRICE")
        e = entry_from_flags(a, cfg)
    else:
        e = m.read_json(m.path("entry.json"), None)
        if not e:
            raise m.TraderError("no %s: run /india-entry first, or give --symbol and --entry" % m.shown(m.path("entry.json")))
        if e.get("status") != "triggered":
            if a.entry is None:
                raise m.TraderError("the entry for %s has not triggered (%s). Plan ahead with --entry PRICE" % (
                    e.get("symbol"), e.get("status")))
            e = dict(e, price=a.entry, trigger_time=None, bar_index=None)
        elif a.entry is not None:
            e = dict(e, price=a.entry)
        today = m.now_ist(a.now).date().isoformat()
        if e.get("date") != today and not a.now:
            raise m.TraderError("%s is from %s, not today (%s): check the entry again" % (
                m.shown(m.path("entry.json")), e.get("date"), today))
    bars = None
    if a.stop and a.stop.lower().startswith("atr"):
        inst = m.resolve(("MCX:" if e["segment"] == "MCX" else "") + e["symbol"], dt.date.fromisoformat(e["date"]), cfg,
                         contract=e.get("contract"))
        bars, _ = m.intraday_bars(inst, 5, a.offline)
    p = make_plan(e, a.stop, a.target, cfg, a.flat_by, bars)
    p["written_at"] = m.now_ist(a.now).strftime("%Y-%m-%d %H:%M")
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
    p = argparse.ArgumentParser(description="Exit Planner: stop and target before the entry. Long side only.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("plan")
    s.add_argument("--stop", default="or-mid")
    s.add_argument("--target", default="2R")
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
    a = p.parse_args(argv)
    if a.cmd == "show":
        doc = m.read_json(m.path("plan.json"), None)
        if not doc:
            raise m.TraderError("no %s yet: run exit.py plan --write" % m.shown(m.path("plan.json")))
        print(json.dumps(doc, indent=2) if a.json else render(doc))
        return 0
    return cmd_plan(a, m.load_config(a.config))


if __name__ == "__main__":
    m.run(main)
