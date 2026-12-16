#!/usr/bin/env python3
"""india-alerts: Price Alerts for NSE stocks, NSE options and indices, and
MCX futures. Each alert rings once, in the chat and as a desktop
notification with a sound ("notify": false in the config turns that off).

  alerts.py add --from-plan              the plan's stop, target and flat-by time
  alerts.py add RELIANCE --above 1300    or --below X, --pct -2 (from the previous close),
                                         --at 15:05 (a time, IST), --bell (the next open)
  alerts.py add RELIANCE26DEC1280CE --below 25 an option's premium; NIFTY / BANKNIFTY work too
  alerts.py list | remove --id 3 | clear
  alerts.py check                        ring what hit since each alert was set, once
  alerts.py quote RELIANCE --write       last closed 1-minute bar -> trader-india/prices.json
  alerts.py status                       is NSE / MCX open now, and the next open

Prices: Upstox's public 1-minute candles (no login), Yahoo for an NSE stock
if Upstox fails. A price is the close of the last COMPLETED 1-minute bar:
close to live, not a live quote. A stop or target counts as hit when any
1-minute bar since the alert was set traded through it.

For an option plan, --from-plan also watches the stock or index that
triggered it at its own stop and target (the levels the premium plan came
from): the premium can reach its stop first, through time decay.
"""

import argparse
import datetime as dt
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(_HERE, "india-core"), os.path.join(_HERE, "..", "india-core")]  # bundled copy first (claude.ai)
import indiacore as m  # noqa: E402


def load():
    return m.read_json(m.path("alerts.json"), None) or {"next_id": 1, "alerts": []}


def save(doc):
    m.write_json(m.path("alerts.json"), doc)


def add_alert(doc, **kw):
    kw["id"] = doc["next_id"]
    doc["next_id"] += 1
    kw.setdefault("rang_at", None)
    doc["alerts"].append(kw)
    return kw


def inst_of(al, day, cfg):
    return m.instrument_for(al["symbol"], al["segment"], day, cfg, contract=al.get("contract"))


def bars_for(inst, offline, cache):
    k = inst["symbol"]
    if k not in cache:
        if offline:
            cache[k] = (m.load_offline(offline, k, m.pinned_day()), "offline")
        else:
            cache[k] = m.intraday_bars(inst, 1, None)
    return cache[k]


def quote(inst, now, offline=None, cache=None):
    cache = {} if cache is None else cache
    bars, src = bars_for(inst, offline, cache)
    step = 1 if not offline else _guess_step(bars)
    done = m.closed_bars([b for b in bars if b[0].date() == now.date()], now, step)
    if not done:
        return None
    b = done[-1]
    return {"price": b[4], "at": (b[0] + dt.timedelta(minutes=step)).strftime("%Y-%m-%d %H:%M"), "bar": m.clock(b[0]),
            "source": "%s, close of the %s %d-minute bar" % (src, m.clock(b[0]), step)}


def _guess_step(bars):
    for i in range(1, len(bars)):
        d = (bars[i][0] - bars[i - 1][0]).total_seconds() / 60
        if 0 < d <= 5:
            return int(d)
    return 1


def prev_close(inst, now, offline=None, cache=None):
    if offline:
        bars, _ = bars_for(inst, offline, cache if cache is not None else {})
        before = [b for b in bars if b[0].date() < now.date()]
        return before[-1][4] if before else None
    days = m.daily_bars(inst, 10, now.date())
    before = [b for b in days if b[0].date() < now.date()]
    return before[-1][4] if before else None


def evaluate(al, inst, now, offline, cache):
    """-> (rang: bool, text) for one alert."""
    kind = al["kind"]
    if kind == "time":
        t = m.at(dt.date.fromisoformat(al["date"]), al["time"])
        if now >= t:
            return True, "it is %s: %s" % (m.say(t), al.get("label") or "time alert")
        return False, None
    if kind == "bell":
        s, o, c = m.session_bounds(al["segment"], now.date())
        if o and now >= o and (al.get("date") is None or now.date().isoformat() >= al["date"]):
            return True, "%s is open (%s, %s)" % (al["segment"], m.say(o), s["why"])
        return False, None
    bars, src = bars_for(inst, offline, cache)
    step = 1 if not offline else _guess_step(bars)
    since = m.parse_ist(al["created"])
    done = [b for b in m.closed_bars(bars, now, step) if b[0] + dt.timedelta(minutes=step) > since and b[0].date() == now.date()]
    if not done:
        return False, None
    lvl = al.get("level")
    t = inst["tick"]
    if kind in ("above", "target"):
        hit = [b for b in done if b[2] >= lvl]
        if hit:
            b = hit[0]
            return True, "%s traded at or above %s (high %s in the %s bar)%s" % (
                inst["symbol"], m.px(lvl, t), m.px(b[2], t), m.say(b[0]), ": " + al["label"] if al.get("label") else
                ": TARGET" if kind == "target" else "")
    elif kind in ("below", "stop"):
        hit = [b for b in done if b[3] <= lvl]
        if hit:
            b = hit[0]
            return True, "%s traded at or below %s (low %s in the %s bar)%s" % (
                inst["symbol"], m.px(lvl, t), m.px(b[3], t), m.say(b[0]), ": " + al["label"] if al.get("label") else
                ": STOP" if kind == "stop" else "")
    elif kind == "pct":
        pc = al.get("prev_close")
        if pc:
            last = done[-1][4]
            ch = m.pct(last, pc)
            if (al["pct"] >= 0 and ch >= al["pct"]) or (al["pct"] < 0 and ch <= al["pct"]):
                return True, "%s is %+.2f%% from the previous close %s (now %s)" % (inst["symbol"], ch, m.px(pc, t), m.px(last, t))
    return False, None


def cmd_add(a, cfg, now):
    doc = load()
    made = []
    created = now.strftime("%Y-%m-%d %H:%M")
    if a.from_plan:
        p = m.read_json(m.path("plan.json"), None)
        if not p:
            raise m.TraderError("no %s: run /india-exit first" % m.shown(m.path("plan.json")))
        base = {"symbol": p["symbol"], "segment": p["segment"], "contract": p.get("contract"), "created": created,
                "date": p["date"]}
        made.append(add_alert(doc, kind="stop", level=p["stop"], **base))
        made.append(add_alert(doc, kind="target", level=p["target"], **base))
        made.append(add_alert(doc, kind="time", time=p["flat_by"], label="flat by: close %s, win or lose" % p["symbol"],
                              **base))
        u = p.get("underlying")
        if u and u.get("stop") and u.get("target"):  # an option: also its signal's levels
            ub = dict(base, symbol=u["symbol"], segment=u["segment"],
                      contract=u.get("contract") if u.get("segment") == "MCX" else None)  # MCX: the very future watched
            up = u.get("direction", "up") == "up"
            made.append(add_alert(doc, kind="below" if up else "above", level=u["stop"],
                                  label="%s reached the level behind the stop of %s" % (u["symbol"], p["symbol"]), **ub))
            made.append(add_alert(doc, kind="above" if up else "below", level=u["target"],
                                  label="%s reached the level behind the target of %s" % (u["symbol"], p["symbol"]), **ub))
    else:
        if not a.symbol:
            raise m.TraderError("name a symbol, or use --from-plan")
        inst = m.resolve(a.symbol, now.date(), cfg, contract=a.contract)
        base = {"symbol": inst["symbol"], "segment": inst["segment"], "contract": inst.get("contract"), "created": created,
                "date": now.date().isoformat()}
        if a.above is not None:
            made.append(add_alert(doc, kind="above", level=a.above, **base))
        if a.below is not None:
            made.append(add_alert(doc, kind="below", level=a.below, **base))
        if a.pct is not None:
            pc = prev_close(inst, now, a.offline, {})
            if pc is None:
                raise m.TraderError("no previous close for %s" % inst["symbol"])
            made.append(add_alert(doc, kind="pct", pct=a.pct, prev_close=pc, **base))
        if a.at:
            m.hm(a.at)
            made.append(add_alert(doc, kind="time", time=a.at, label="time alert for %s" % inst["symbol"], **base))
        if a.bell:
            d = now.date()
            s, o, c = m.session_bounds(inst["segment"], d, cfg)
            if not o or now >= o:
                d2 = d
                for _ in range(10):
                    d2 += dt.timedelta(days=1)
                    if m.session(inst["segment"], d2, cfg)["kind"] != "closed":
                        break
                d = d2
            made.append(add_alert(doc, kind="bell", **dict(base, date=d.isoformat())))
        if not made:
            raise m.TraderError("say what to watch: --above, --below, --pct, --at or --bell")
    save(doc)
    for al in made:
        print("Added #%d %s" % (al["id"], describe(al)))
    return 0


def describe(al):
    k = al["kind"]
    who = al["symbol"] + (" " + al["contract"] if al.get("contract") and al["segment"] == "MCX" else "")
    if k in ("above", "target"):
        return "%s at or above %s%s" % (who, m.group_in("%.2f" % al["level"]), " (target)" if k == "target" else "")
    if k in ("below", "stop"):
        return "%s at or below %s%s" % (who, m.group_in("%.2f" % al["level"]), " (stop)" if k == "stop" else "")
    if k == "pct":
        return "%s %+g%% from the previous close %s" % (who, al["pct"], m.group_in("%.2f" % al["prev_close"]))
    if k == "time":
        return "%s %s: %s" % (al["date"], m.say_hm(dt.date.fromisoformat(al["date"]), al["time"]), al.get("label"))
    if k == "bell":
        return "%s opening bell on %s" % (al["segment"], al["date"])
    return k


def cmd_check(a, cfg, now):
    doc = load()
    live = [al for al in doc["alerts"] if not al.get("rang_at")]
    if not live:
        print("No alerts waiting.")
        return 1
    cache, rang, quotes = {}, 0, {}
    for al in live:
        try:
            inst = None if al["kind"] in ("time", "bell") else inst_of(al, now.date(), cfg)
            hit, text = evaluate(al, inst, now, a.offline, cache)
            if inst and inst["symbol"] not in quotes:
                q = quote(inst, now, a.offline, cache)
                if q:
                    quotes[inst["symbol"]] = q
        except m.TraderError as e:
            print("#%d %s: could not check (%s)" % (al["id"], al["symbol"], e))
            continue
        if hit:
            al["rang_at"] = now.strftime("%Y-%m-%d %H:%M")
            rang += 1
            print("RING #%d %s" % (al["id"], text))
            m.notify("Alert #%d: %s" % (al["id"], al["symbol"]), text, cfg)
    save(doc)
    for s, q in quotes.items():
        print("%s last %s (%s)" % (s, m.group_in("%.2f" % q["price"]), q["source"]))
    if a.write and quotes:
        write_prices(quotes)
    if not rang:
        print("Nothing hit (%d alert%s waiting, checked %s)." % (len(live), "" if len(live) == 1 else "s", m.say(now)))
    return 0 if rang else 1


def write_prices(quotes):
    doc = m.read_json(m.path("prices.json"), None) or {"prices": {}}
    doc.setdefault("prices", {}).update(quotes)
    m.write_json(m.path("prices.json"), doc)


def cmd_quote(a, cfg, now):
    inst = m.resolve(a.symbol, now.date(), cfg, contract=a.contract)
    q = quote(inst, now, a.offline, {})
    if not q:
        raise m.TraderError("no completed bar today for %s yet" % inst["symbol"])
    print("%s %s at %s (%s). Close to live, not a live quote." % (
        m.describe(inst), m.px(q["price"], inst["tick"]), m.say(m.parse_ist(q["at"])), q["source"]))
    if a.write:
        write_prices({inst["symbol"]: q})
        print("Saved to %s for india-budget and india-risk (fresh for 15 minutes)." % m.shown(m.path("prices.json")))
    return 0


def cmd_status(a, cfg, now):
    for seg in ("NSE", "MCX"):
        s, o, c = m.session_bounds(seg, now.date(), cfg)
        if o and o <= now < c:
            print("%s is OPEN until %s (%s)." % (seg, m.say(c), s["why"]))
        else:
            d = now.date() if (o and now < o) else now.date() + dt.timedelta(days=1)
            for _ in range(15):
                s2 = m.session(seg, d, cfg)
                if s2["kind"] != "closed":
                    break
                d += dt.timedelta(days=1)
            why = s["why"] if s["kind"] == "closed" else "after the close" if o and now >= c else "before the open"
            print("%s is CLOSED (%s). Next open: %s %s%s." % (seg, why, d.strftime("%a %Y-%m-%d"), m.say_hm(d, s2["open"]),
                                                                 " (evening session only)" if s2["kind"] == "evening" else ""))
        if s.get("note"):
            print("  " + s["note"])
    return 0


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Price Alerts: each alert rings once.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("add")
    s.add_argument("symbol", nargs="?")
    s.add_argument("--from-plan", action="store_true", help="the plan's stop, target and flat-by (and, for an option, its signal's levels)")
    s.add_argument("--above", type=float)
    s.add_argument("--below", type=float)
    s.add_argument("--pct", type=float)
    s.add_argument("--at")
    s.add_argument("--bell", action="store_true")
    s.add_argument("--contract")
    s = sub.add_parser("check")
    s.add_argument("--write", action="store_true", help="also save the prices to trader-india/prices.json")
    s = sub.add_parser("quote")
    s.add_argument("symbol")
    s.add_argument("--write", action="store_true")
    s.add_argument("--contract")
    sub.add_parser("list")
    s = sub.add_parser("remove")
    s.add_argument("--id", type=int, required=True)
    sub.add_parser("clear")
    sub.add_parser("status")
    for sp in sub.choices.values():
        sp.add_argument("--now")
        sp.add_argument("--offline")
        sp.add_argument("--config")
    a = p.parse_args(argv)
    cfg = m.load_config(a.config)
    now = m.now_ist(a.now)
    if a.cmd == "list":
        doc = load()
        if not doc["alerts"]:
            print("No alerts.")
        for al in doc["alerts"]:
            print("#%d %s%s" % (al["id"], describe(al), "  [rang %s]" % al["rang_at"] if al.get("rang_at") else ""))
        return 0
    if a.cmd == "remove":
        doc = load()
        n = len(doc["alerts"])
        doc["alerts"] = [x for x in doc["alerts"] if x["id"] != a.id]
        save(doc)
        print("Removed #%d." % a.id if len(doc["alerts"]) < n else "No alert #%d." % a.id)
        return 0
    if a.cmd == "clear":
        save({"next_id": load()["next_id"], "alerts": []})
        print("All alerts cleared.")
        return 0
    return {"add": cmd_add, "check": cmd_check, "quote": cmd_quote, "status": cmd_status}[a.cmd](a, cfg, now)


if __name__ == "__main__":
    m.run(main)
