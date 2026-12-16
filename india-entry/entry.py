#!/usr/bin/env python3
"""india-entry: the Entry Timer for NSE stocks and MCX futures.

Watches a setup bar by bar and calls the entry on the first COMPLETED bar
that CLOSES above the opening-range high (or a level you give). Long side
only. It never places an order.

  entry.py check RELIANCE                     opening range, 5-minute bars
  entry.py check CRUDEOIL --write             also save trader-india/entry.json
  entry.py check TCS --setup level --level 3450
  entry.py check GOLDM --interval 1 --min-volume-x 1.5
  entry.py watch RELIANCE --until 14:45       one line per closed bar
  entry.py check CRUDEOIL --or-start 18:30    range from 18:30 IST instead of the open
  entry.py watchlist                          every hit in trader-india/watchlist.json

Bars: Upstox's public candle API (no login), Yahoo for an NSE stock if
Upstox fails. Times are India time (IST), worked out here.
"""

import argparse
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "india-core"))
import indiacore as m  # noqa: E402


def evaluate(inst, bars, now, cfg, setup="orb", level=None, minutes=5, or_minutes=None, min_volume_x=None,
             source="Upstox", or_start=None):
    """The entry state at `now` from the day's bars. Pure: no network."""
    day = now.date()
    sess, rules = m.seg_rules(cfg, inst["segment"], day)
    res = {"symbol": inst["symbol"], "segment": inst["segment"], "contract": inst.get("contract"),
           "kite_symbol": inst.get("kite_symbol"), "date": day.isoformat(), "setup": setup,
           "interval": minutes, "as_of": now.strftime("%Y-%m-%d %H:%M"), "source": source,
           "session": {k: sess.get(k) for k in ("kind", "open", "close", "why")}, "tick": inst["tick"]}
    if sess.get("note"):
        res["calendar_note"] = sess["note"]
    if sess["kind"] == "closed":
        return dict(res, status="closed", reason="%s is closed today (%s)" % (inst["segment"], sess["why"]))
    if or_minutes is None:
        or_minutes = rules["or_minutes"]
    if or_minutes % minutes:
        raise m.TraderError("the opening range (%d min) must be a whole number of %d-minute bars" % (or_minutes, minutes))
    sess_open = m.at(day, sess["open"])
    open_dt = m.at(day, or_start) if or_start else sess_open
    if open_dt < sess_open or open_dt >= m.at(day, sess["close"]):
        raise m.TraderError("--or-start %s is outside today's %s session (%s to %s)" % (
            or_start, inst["segment"], sess["open"], sess["close"]))
    if (open_dt - sess_open).total_seconds() % (minutes * 60):
        raise m.TraderError("--or-start %s is not on the %d-minute grid" % (or_start, minutes))
    or_end = open_dt + dt.timedelta(minutes=or_minutes)
    first_entry = max(or_end, m.at(day, rules["no_entries_before"]))
    last_entry = m.at(day, rules["no_entries_after"])
    res.update(or_minutes=or_minutes, or_start=m.clock(open_dt), no_entries_before=m.clock(first_entry), no_entries_after=rules["no_entries_after"],
               flat_by=rules["flat_by"])
    if now < sess_open:
        return dict(res, status="pre-open", reason="%s opens at %s IST%s" % (
            inst["segment"], sess["open"], " (evening session only today)" if sess["kind"] == "evening" else ""))
    todays = m.on_grid(m.day_bars(bars, day, sess_open, m.at(day, sess["close"])), minutes, sess_open)
    closed = m.closed_bars(todays, now, minutes)
    step = dt.timedelta(minutes=minutes)
    forming = [b for b in todays if b[0] <= now < b[0] + step]  # the one bar in progress, if any
    rng = m.opening_range(closed, open_dt, or_minutes, minutes)
    if setup == "orb":
        if now < or_end:
            return dict(res, status="forming", reason="the %d-minute opening range runs %s to %s; it is still forming"
                        % (or_minutes, m.clock(open_dt), m.clock(or_end)))
        if not rng:
            return dict(res, status="no-data", reason="no bars for the opening range from %s" % source)
        hi, lo, used, expected = rng
        res.update(or_high=hi, or_low=lo, or_bars=used, or_bars_expected=expected)
        if used < expected:
            res["or_warning"] = "only %d of %d opening-range bars came back" % (used, expected)
        lvl = hi
    else:
        if level is None:
            raise m.TraderError("--setup level needs --level PRICE")
        lvl = float(level)
        if rng:
            res.update(or_high=rng[0], or_low=rng[1], or_bars=rng[2], or_bars_expected=rng[3])
    res["level"] = lvl
    after = [b for b in closed if b[0] >= or_end]
    rv = None
    if min_volume_x and rng:
        rbars = [b for b in closed if open_dt <= b[0] < or_end]
        rv = sum(b[5] for b in rbars) / len(rbars) if rbars else None
    idx0 = len([b for b in closed if b[0] < or_end])
    for i, b in enumerate(after):
        close_t = b[0] + dt.timedelta(minutes=minutes)
        if b[4] > lvl:
            if min_volume_x:
                vx = (b[5] / rv) if rv else None
                if vx is None or vx < float(min_volume_x):
                    continue
                res["volume_x"] = round(vx, 2)
            if close_t < first_entry:
                continue  # a close above before entries open is not an entry
            if close_t > last_entry:
                return dict(res, status="expired", reason="the first close above %s came at %s, after your %s cutoff"
                            % (m.px(lvl, inst["tick"]), m.clock(close_t), rules["no_entries_after"]))
            return dict(res, status="triggered", price=b[4], trigger_time=m.clock(close_t),
                        bar_start=m.clock(b[0]), bar_index=idx0 + i + 1, bar_volume=b[5],
                        over_pct=round(m.pct(b[4], lvl), 2))
    last = closed[-1] if closed else None
    if now >= last_entry:
        return dict(res, status="expired", reason="no close above %s by %s, the last time for a new entry"
                    % (m.px(lvl, inst["tick"]), rules["no_entries_after"]))
    if not last:
        return dict(res, status="no-data", reason="no closed bars yet from %s" % source)
    out = dict(res, status="waiting", last_close=last[4], last_bar=m.clock(last[0]),
               gap=round(lvl - last[4], 6), gap_pct=round(m.pct(last[4], lvl), 2))
    if forming:
        f = forming[-1]
        out["forming"] = {"bar": m.clock(f[0]), "so_far": f[4], "closes_at": m.clock(f[0] + dt.timedelta(minutes=minutes))}
    return out


def render(r, inst):
    t = inst["tick"]
    head = "%s  %s %s IST  %s on %d-minute bars (%s)" % (
        m.describe(inst), r["date"], r["as_of"][11:], "opening-range breakout (%s-minute range)" % r.get("or_minutes")
        if r["setup"] == "orb" else "level breakout", r["interval"], r["source"])
    lines = [head]
    if inst.get("note"):
        lines.append("Contract: " + inst["note"])
    if r.get("calendar_note"):
        lines.append("Calendar: " + r["calendar_note"])
    st = r["status"]
    if st in ("closed", "pre-open", "forming", "no-data"):
        lines.append(st.upper().replace("-", " ") + "  " + r["reason"] + ".")
        return "\n".join(lines)
    if r.get("or_high") is not None:
        lines.append("Opening range %s-%s: high %s, low %s (%d of %d bars)." % (
            r["or_start"], m.add_minutes(r["or_start"], r["or_minutes"]),
            m.px(r["or_high"], t), m.px(r["or_low"], t), r["or_bars"], r["or_bars_expected"]))
    if r.get("or_warning"):
        lines.append("Warning: " + r["or_warning"] + ".")
    if st == "triggered":
        lines.append("TRIGGERED %s IST at %s: the %s bar (bar %d) closed above %s (+%.2f%%)%s." % (
            r["trigger_time"], m.px(r["price"], t), r["bar_start"], r["bar_index"], m.px(r["level"], t), r["over_pct"],
            ", volume %.2fx the range's average" % r["volume_x"] if r.get("volume_x") else ""))
        lines.append("This is the moment to get in, if you take the trade. Nothing was placed.")
        lines.append("Next: set the stop and target BEFORE you buy: /india-exit (exit.py plan).")
    elif st == "waiting":
        lines.append("WAITING  last close %s (%s bar), %s %s the level %s (%+.2f%%)." % (
            m.px(r["last_close"], t), r["last_bar"], m.px(abs(r["gap"]), t), "under" if r["gap"] > 0 else "at",
            m.px(r["level"], t), r["gap_pct"]))
        f = r.get("forming")
        if f:
            lines.append("The %s bar is still forming (%s so far, closes %s); it does not count until it closes." % (
                f["bar"], m.px(f["so_far"], t), f["closes_at"]))
        lines.append("Entries allowed %s to %s IST." % (r["no_entries_before"], r["no_entries_after"]))
    elif st == "expired":
        lines.append("EXPIRED  " + r["reason"] + ". No entry today on this setup.")
    return "\n".join(lines)


def write_entry(r, inst):
    doc = dict(r)
    doc.update(name=inst["name"], exchange=inst["exchange"], point_value=inst["point_value"],
               qty_unit=inst["qty_unit"], unit=inst["unit"], expiry=inst.get("expiry"), key=inst["key"])
    m.write_json(m.path("entry.json"), doc)


def cmd_check(a, cfg):
    now = m.now_ist(a.now)
    inst = m.resolve(a.symbol, now.date(), cfg, contract=a.contract, next_month=a.next)
    bars, src = m.intraday_bars(inst, a.interval, a.offline)
    r = evaluate(inst, bars, now, cfg, a.setup, a.level, a.interval, a.or_minutes, a.min_volume_x, src, a.or_start)
    if a.write or (a.watching and r["status"] == "triggered"):
        write_entry(r, inst)
    if a.json:
        print(json.dumps(r, indent=2, default=str))
    else:
        print(render(r, inst))
    return r


def cmd_watch(a, cfg):
    """Re-check just after each bar closes. With --now or --offline it replays
    the day on a simulated clock without waiting."""
    simulated = bool(a.now or a.offline)
    now = m.now_ist(a.now)
    inst = m.resolve(a.symbol, now.date(), cfg, contract=a.contract, next_month=a.next)
    sess, rules = m.seg_rules(cfg, inst["segment"], now.date())
    if sess["kind"] == "closed":
        print("%s is closed today (%s)." % (inst["segment"], sess["why"]))
        return 1
    until = m.at(now.date(), a.until or rules["no_entries_after"])
    bars_all = None
    seen = None
    while True:
        if simulated:
            if bars_all is None:
                bars_all, src = m.intraday_bars(inst, a.interval, a.offline)
            bars = bars_all
        else:
            bars, src = m.intraday_bars(inst, a.interval, None)
        r = evaluate(inst, bars, now, cfg, a.setup, a.level, a.interval, a.or_minutes, a.min_volume_x, src, a.or_start)
        key = (r["status"], r.get("last_bar"))
        if key != seen:
            seen = key
            if r["status"] == "waiting":
                print("%s  waiting: last close %s (%s bar), level %s" % (
                    m.clock(now), m.px(r["last_close"], inst["tick"]), r["last_bar"], m.px(r["level"], inst["tick"])))
            else:
                print("%s  %s" % (m.clock(now), r["status"]))
            sys.stdout.flush()
        if r["status"] == "triggered":
            write_entry(r, inst)
            print(render(r, inst))
            return 0
        if r["status"] in ("expired", "closed", "no-data") and now >= until or r["status"] == "expired":
            print(render(r, inst))
            return 1
        if now >= until:
            print("Stopped at %s IST (--until) without a trigger." % m.clock(now))
            return 1
        # next wake: 20 seconds after the next bar closes
        step = a.interval * 60
        open_dt = m.at(now.date(), sess["open"])
        k = int((now - open_dt).total_seconds() // step) + 1
        nxt = open_dt + dt.timedelta(seconds=k * step + (0 if simulated else 20))
        if simulated:
            now = nxt
        else:
            time.sleep(max(5.0, (nxt - m.now_ist()).total_seconds()))
            now = m.now_ist()


def cmd_watchlist(a, cfg):
    wl = m.read_json(m.path("watchlist.json"), None)
    if not wl or not wl.get("hits"):
        print("No hits in %s: run /india-scanner first." % m.shown(m.path("watchlist.json")))
        return 1
    now = m.now_ist(a.now)
    as_of = str(wl.get("as_of") or "")[:10]
    if as_of != now.date().isoformat():
        print("Note: this watchlist is from %s (a %s scan), not today. Re-run /india-scanner for today's hits."
              % (as_of or "an unknown day", wl.get("mode", "")))
    trig = 0
    for h in wl["hits"][: a.limit]:
        sym = ("MCX:" if h.get("segment") == "MCX" else "") + h["symbol"]
        try:
            inst = m.resolve(sym, now.date(), cfg)
            bars, src = m.intraday_bars(inst, a.interval, a.offline)
            r = evaluate(inst, bars, now, cfg, "orb", None, a.interval, a.or_minutes, a.min_volume_x, src, a.or_start)
        except m.TraderError as e:
            print("%-12s error: %s" % (h["symbol"], e))
            continue
        if r["status"] == "triggered":
            trig += 1
            print("%-12s TRIGGERED %s at %s (range high %s)" % (h["symbol"], r["trigger_time"], m.px(r["price"], inst["tick"]),
                                                               m.px(r["level"], inst["tick"])))
        elif r["status"] == "waiting":
            print("%-12s waiting  last %s, level %s (%+.2f%%)" % (h["symbol"], m.px(r["last_close"], inst["tick"]),
                                                                m.px(r["level"], inst["tick"]), r["gap_pct"]))
        else:
            print("%-12s %s" % (h["symbol"], r["status"]))
        if not a.offline:
            time.sleep(0.2)
    return 0 if trig else 1


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Entry Timer: NSE stocks and MCX futures, long side only.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("check", "watch", "watchlist"):
        s = sub.add_parser(name)
        if name != "watchlist":
            s.add_argument("symbol")
            s.add_argument("--setup", choices=("orb", "level"), default="orb")
            s.add_argument("--level", type=float)
            s.add_argument("--contract", help="an MCX contract, e.g. CRUDEOIL27JANFUT")
            s.add_argument("--next", action="store_true", help="MCX: the next contract month")
        else:
            s.add_argument("--limit", type=int, default=30)
        s.add_argument("--interval", type=int, choices=(1, 5), default=5, help="bar minutes")
        s.add_argument("--or-minutes", type=int)
        s.add_argument("--or-start", help="start the opening range at HH:MM IST instead of the session open "
                       "(MCX: e.g. 17:00 for the evening, when US markets join)")
        s.add_argument("--min-volume-x", type=float)
        s.add_argument("--now", help='pin the clock, "YYYY-MM-DD HH:MM" IST')
        s.add_argument("--offline", help="a saved bar file (Upstox or Yahoo JSON, .gz ok) or a folder of SYMBOL.json")
        s.add_argument("--json", action="store_true")
        s.add_argument("--write", action="store_true")
        s.add_argument("--config")
        if name == "watch":
            s.add_argument("--until", help="stop at HH:MM IST (default: your no-new-entries time)")
    a = p.parse_args(argv)
    a.watching = a.cmd == "watch"
    cfg = m.load_config(a.config)
    if a.cmd == "check":
        r = cmd_check(a, cfg)
        return 0 if r["status"] == "triggered" else 1
    if a.cmd == "watch":
        return cmd_watch(a, cfg)
    return cmd_watchlist(a, cfg)


if __name__ == "__main__":
    m.run(main)
