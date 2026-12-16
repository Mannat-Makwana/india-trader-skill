#!/usr/bin/env python3
"""india-entry: the Entry Timer for NSE stocks, NSE and MCX options and MCX futures.

Watches a setup bar by bar and calls the entry on the first COMPLETED bar
that CLOSES above the opening-range high (or a level you give). You only
ever buy. With an option, a call (CE) triggers when the underlying closes
above its range high and a put (PE) when it closes BELOW its range low:
buying a put is still buying. It never places an order.

  entry.py check RELIANCE                     opening range, 5-minute bars
  entry.py check CRUDEOIL --write             also save the entry for /india-exit
  entry.py check TCS --setup level --level 3450
  entry.py check GOLDM --interval 1 --min-volume-x 1.5
  entry.py check CRUDEOIL --or-start us-open  range from the US open (19:30 IST in US winter)
  entry.py check CRUDEOIL --or-start 18:00    range from 18:00 IST instead of the open
  entry.py check RELIANCE --option CE         buy the at-the-money call when RELIANCE breaks up
  entry.py check NIFTY --option PE --strike otm1 --expiry next
  entry.py check RELIANCE26DEC1280CE          a breakout on the option's own premium chart
  entry.py watch CRUDEOILM --option CE        MCX: buy a crude mini call (on the future) at the breakout
  entry.py watch RELIANCE --until 14:45       one line per closed bar
  entry.py watch CRUDEOILM,GOLDM,SILVERM --interval 1,5 --or-start 18:00
                                              one process, every symbol on 1- and 5-minute bars
  entry.py watchlist                          every hit in trader-india/watchlist.json
  entry.py list                               today's triggers, saved in trader-india/entries/

Bars: Upstox's public candle API (no login), Yahoo for an NSE stock or
index if Upstox fails. Rules and flags are India time (IST); with
"display_tz" in the config the times are also shown in your own zone.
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


def or_start_for(text, inst, day):
    """--or-start: "HH:MM" (IST) or "us-open". -> ("HH:MM" or None, note or None)"""
    if not text:
        return None, None
    if str(text).strip().lower() in ("us-open", "us", "usopen"):
        if inst["segment"] != "MCX":
            raise m.TraderError("--or-start us-open is for MCX commodities: NSE closes at 15:30 IST, before the US opens")
        t, why = m.us_open(inst["symbol"], day)
        return t, "range from the US open: %s = %s" % (why, m.say_hm(day, t))
    m.hm(text)
    return text, None


def evaluate(inst, bars, now, cfg, setup="orb", level=None, minutes=5, or_minutes=None, min_volume_x=None,
             source="Upstox", or_start=None, direction="up"):
    """The entry state at `now` from the day's bars. Pure: no network.
    direction "up": the first close ABOVE the range high (or the level);
    "down": the first close BELOW the range low (only to buy a put)."""
    day = now.date()
    sess, rules = m.seg_rules(cfg, inst["segment"], day)
    res = {"symbol": inst["symbol"], "segment": inst["segment"], "contract": inst.get("contract"),
           "kite_symbol": inst.get("kite_symbol"), "date": day.isoformat(), "setup": setup, "direction": direction,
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
        raise m.TraderError("--or-start %s is outside today's %s session (%s to %s IST)" % (
            or_start, inst["segment"], sess["open"], sess["close"]))
    if (open_dt - sess_open).total_seconds() % (minutes * 60):
        raise m.TraderError("--or-start %s is not on the %d-minute grid" % (or_start, minutes))
    or_end = open_dt + dt.timedelta(minutes=or_minutes)
    first_entry = max(or_end, m.at(day, rules["no_entries_before"]))
    last_entry = m.at(day, rules["no_entries_after"])
    res.update(or_minutes=or_minutes, or_start=m.clock(open_dt), no_entries_before=m.clock(first_entry),
               no_entries_after=rules["no_entries_after"], flat_by=rules["flat_by"])
    if now < sess_open:
        return dict(res, status="pre-open", reason="%s opens at %s%s" % (
            inst["segment"], m.say_hm(day, sess["open"]), " (evening session only today)" if sess["kind"] == "evening" else ""))
    todays = m.on_grid(m.day_bars(bars, day, sess_open, m.at(day, sess["close"])), minutes, sess_open)
    closed = m.closed_bars(todays, now, minutes)
    step = dt.timedelta(minutes=minutes)
    forming = [b for b in todays if b[0] <= now < b[0] + step]  # the one bar in progress, if any
    rng = m.opening_range(closed, open_dt, or_minutes, minutes)
    up = direction == "up"
    if setup == "orb":
        if now < or_end:
            return dict(res, status="forming", reason="the %d-minute opening range runs %s to %s; it is still forming"
                        % (or_minutes, m.say(open_dt), m.say(or_end)))
        if not rng:
            return dict(res, status="no-data", reason="no bars for the opening range from %s" % source)
        hi, lo, used, expected = rng
        res.update(or_high=hi, or_low=lo, or_bars=used, or_bars_expected=expected)
        if used < expected:
            res["or_warning"] = "only %d of %d opening-range bars came back" % (used, expected)
        lvl = hi if up else lo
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
    word = "above" if up else "below"
    for i, b in enumerate(after):
        close_t = b[0] + dt.timedelta(minutes=minutes)
        if (b[4] > lvl) if up else (b[4] < lvl):
            if min_volume_x:
                vx = (b[5] / rv) if rv else None
                if vx is None or vx < float(min_volume_x):
                    continue
                res["volume_x"] = round(vx, 2)
            if close_t < first_entry:
                continue  # a close past the level before entries open is not an entry
            if close_t > last_entry:
                return dict(res, status="expired", reason="the first close %s %s came at %s, after your %s cutoff"
                            % (word, m.px(lvl, inst["tick"]), m.say(close_t), m.say_hm(day, rules["no_entries_after"])))
            return dict(res, status="triggered", price=b[4], trigger_time=m.clock(close_t),
                        bar_start=m.clock(b[0]), bar_index=idx0 + i + 1, bar_volume=b[5],
                        over_pct=round(abs(m.pct(b[4], lvl)), 2))
    last = closed[-1] if closed else None
    if now >= last_entry:
        return dict(res, status="expired", reason="no close %s %s by %s, the last time for a new entry"
                    % (word, m.px(lvl, inst["tick"]), m.say_hm(day, rules["no_entries_after"])))
    if not last:
        return dict(res, status="no-data", reason="no closed bars yet from %s" % source)
    out = dict(res, status="waiting", last_close=last[4], last_bar=m.clock(last[0]),
               gap=round((lvl - last[4]) if up else (last[4] - lvl), 6),
               gap_pct=round(m.pct(last[4], lvl), 2))
    if forming:
        f = forming[-1]
        out["forming"] = {"bar": m.clock(f[0]), "so_far": f[4], "closes_at": m.clock(f[0] + dt.timedelta(minutes=minutes))}
    return out


# --------------------------------------------------------------------------
# Options on the signal

def option_side(a, inst):
    """-> (option type or None, direction). Checks the combination."""
    typ = (getattr(a, "option", None) or "").upper() or None
    if typ is None:
        return None, "up"
    if typ not in ("CE", "PE"):
        raise m.TraderError('--option "%s": use CE (a call, for a move up) or PE (a put, for a move down)' % a.option)
    if m.is_option_seg(inst["segment"]):
        raise m.TraderError("%s is already an option: drop --option (its own premium chart is the signal)" % inst["symbol"])
    return typ, "up" if typ == "CE" else "down"


def pick_option(inst, spot, typ, day, cfg, strike=None, expiry=None):
    """-> (option instrument, note) for the underlying at this price. On MCX
    it prefers the options written on the very future being watched, so the
    trigger price is the price the option is on."""
    rows_all = [x for x in m.option_rows(inst["symbol"]) if x["type"] == typ and x["expiry"] >= day]
    same = [x for x in rows_all if inst["segment"] == "MCX" and x.get("ukey") == inst.get("key")]
    if same and not expiry:
        gap = int((cfg.get("options") or {}).get("min_days_to_expiry", 2))
        exps = sorted({x["expiry"] for x in same})
        ok = [e for e in exps if (e - day).days >= gap] or exps
        exp, note = ok[0], None
        if ok[0] != exps[0]:
            note = "the %s expiry is under %d days away: using %s" % (exps[0].isoformat(), gap, ok[0].isoformat())
    else:
        exp, note = m.choose_expiry(inst["symbol"], day, cfg, expiry)
    rows = [x for x in rows_all if x["expiry"] == exp]
    k = m.choose_strike(rows, spot, typ, strike or (cfg.get("options") or {}).get("strike", "atm"))
    row = [x for x in rows if x["strike"] == k][0]
    return m.option_inst(row, inst["symbol"], day), note


def attach_option(r, inst, typ, a, cfg, now):
    """After the underlying triggers: pick the contract at the trigger price
    and read its premium in the same bar (Upstox option candles)."""
    day = now.date()
    oi, note = pick_option(inst, r["price"], typ, day, cfg, a.strike, a.expiry)
    S = r["price"]
    start = m.at(day, r["bar_start"])
    if oi.get("on_future") and oi.get("underlying_key") and oi["underlying_key"] != inst.get("key"):
        # the option is on another month's future: price it off that future's same bar
        try:
            fb, _ = m.bar_at(m.upstox_intraday(oi["underlying_key"], r["interval"]), start)
            if fb is not None:
                S = fb[4]
                note = ((note + "; ") if note else "") + "it is written on %s, at %s in the same bar" % (
                    oi.get("underlying_contract") or "another future", m.px(S, inst["tick"]))
        except m.TraderError:
            note = ((note + "; ") if note else "") + "it is written on %s; that future's price could not be read" % (
                oi.get("underlying_contract") or "another future")
    if a.option_offline:
        obars = m.load_offline(a.option_offline, oi["symbol"], day)
    else:
        obars = m.upstox_intraday(oi["key"], r["interval"])
    b, stale = m.bar_at(obars, start)
    trig = m.at(day, r["trigger_time"])
    o = {"symbol": oi["symbol"], "contract": oi["contract"], "key": oi["key"], "name": oi["name"],
         "underlying": inst["symbol"], "strike": oi["strike"], "type": typ, "expiry": oi["expiry"],
         "monthly": oi["monthly"], "lot_size": oi["lot_size"], "tick": oi["tick"], "kite_symbol": oi["kite_symbol"],
         "expiry_note": note, "segment": oi["segment"], "exchange": oi["exchange"], "on_future": oi.get("on_future", False),
         "expiry_time": oi.get("expiry_time"), "lot_desc": oi.get("lot_desc"), "unit": oi.get("unit"), "underlying_key": oi.get("underlying_key"),
         "underlying_contract": oi.get("underlying_contract"), "underlying_price": S}
    if b is None:
        o["error"] = "no %s trade today by the %s bar: too thin to trade" % (oi["symbol"], r["bar_start"])
        r["option"] = o
        return r
    today = [x for x in obars if x[0].date() == day and x[0] <= start]
    o.update(premium=b[4], premium_bar=m.clock(b[0]), premium_stale=stale,
             volume_today=sum(x[5] for x in today), oi=b[6] if len(b) > 6 else None)
    T = m.opt_T(trig, oi)
    rf = m.risk_free(cfg)
    fut = bool(oi.get("on_future"))
    iv = m.implied_vol(b[4], S, oi["strike"], T, rf, typ, fut)
    o["days_to_expiry"] = round(T * 365, 2)
    if iv:
        g = m.greeks(S, oi["strike"], T, rf, iv, typ, fut)
        o.update(iv=round(iv, 4), delta=round(g["delta"], 3), theta_day=round(g["theta_day"], 2), gamma=round(g["gamma"], 5))
    else:
        o["iv_note"] = "the premium is at or under its value if exercised now: implied volatility cannot be read from it"
    r["option"] = o
    return r


def preview_option(inst, r, typ, a, cfg, now):
    """Which contract a trigger would buy, at the last price (no bar fetch)."""
    spot = r.get("last_close") or r.get("or_high")
    if spot is None:
        return None
    try:
        oi, note = pick_option(inst, spot, typ, now.date(), cfg, a.strike, a.expiry)
    except m.TraderError as e:
        return "Option: %s." % e
    return "Option: on a trigger it buys %s (%s, lot %s), picked at the trigger price.%s" % (
        oi["symbol"], oi["name"], m.group_in(str(oi["lot_size"])), (" Note: " + note + ".") if note else "")


# --------------------------------------------------------------------------
# Output

def render(r, inst):
    t = inst["tick"]
    day = dt.date.fromisoformat(r["date"])
    now_t = m.parse_ist(r["as_of"])
    up = r.get("direction", "up") == "up"
    if r["setup"] == "orb":
        what = "opening-range %s (%s-minute range)" % ("breakout" if up else "breakdown, for a put", r.get("or_minutes"))
    else:
        what = "level %s" % ("breakout" if up else "breakdown, for a put")
    lines = ["%s  %s %s  %s on %d-minute bars (%s)" % (m.describe(inst), r["date"], m.say(now_t), what, r["interval"], r["source"])]
    if inst.get("note"):
        lines.append("Contract: " + inst["note"])
    if r.get("or_note"):
        lines.append("Range: " + r["or_note"])
    if r.get("calendar_note"):
        lines.append("Calendar: " + r["calendar_note"])
    st = r["status"]
    if st in ("closed", "pre-open", "forming", "no-data"):
        lines.append(st.upper().replace("-", " ") + "  " + r["reason"] + ".")
        if r.get("option_preview"):
            lines.append(r["option_preview"])
        return "\n".join(lines)
    if r.get("or_high") is not None:
        lines.append("Opening range %s to %s: high %s, low %s (%d of %d bars)." % (
            m.say_hm(day, r["or_start"]), m.say_hm(day, m.add_minutes(r["or_start"], r["or_minutes"])),
            m.px(r["or_high"], t), m.px(r["or_low"], t), r["or_bars"], r["or_bars_expected"]))
    if r.get("or_warning"):
        lines.append("Warning: " + r["or_warning"] + ".")
    if st == "triggered":
        lines.append("TRIGGERED %s at %s: the %s bar (bar %d) closed %s %s (%s%.2f%%)%s." % (
            m.say_hm(day, r["trigger_time"]), m.px(r["price"], t), m.say_hm(day, r["bar_start"]), r["bar_index"],
            "above" if up else "below", m.px(r["level"], t), "+" if up else "-", r["over_pct"],
            ", volume %.2fx the range's average" % r["volume_x"] if r.get("volume_x") else ""))
        o = r.get("option")
        if o:
            if o.get("error"):
                lines.append("Option %s: %s." % (o["symbol"], o["error"]))
            else:
                lot_words = ("lot %s = %s a lot" % (o.get("lot_desc"), m.inr(o["premium"] * o["lot_size"]))
                             if o.get("segment") == "MCXO" else
                             "lot %s shares = %s a lot" % (m.group_in(str(o["lot_size"])), m.inr(o["premium"] * o["lot_size"])))
                lines.append("Option to buy: %s (%s). Premium %s in the same bar%s; %s." % (
                    o["symbol"], o["name"], m.px(o["premium"], o["tick"]),
                    " (its last trade was the %s bar: thin)" % m.say_hm(day, o["premium_bar"]) if o.get("premium_stale") else "",
                    lot_words))
                if o.get("iv"):
                    lines.append("  Implied volatility %.1f%%, delta %.2f, time decay about %s a day on the premium (%s a lot); "
                                 "%s days to expiry." % (o["iv"] * 100, o["delta"], m.inr(abs(o["theta_day"])),
                                                        m.inr(abs(o["theta_day"]) * o["lot_size"]), o["days_to_expiry"]))
                elif o.get("iv_note"):
                    lines.append("  " + o["iv_note"] + ".")
                if o.get("expiry_note"):
                    lines.append("  Expiry: " + o["expiry_note"] + ".")
        lines.append("This is the moment to get in, if you take the trade. Nothing was placed.")
        lines.append("Next: set the stop and target BEFORE you buy: /india-exit (exit.py plan --from %s)." % r["symbol"])
    elif st == "waiting":
        lines.append("WAITING  last close %s (%s bar), %s %s the level %s (%+.2f%%)." % (
            m.px(r["last_close"], t), m.say_hm(day, r["last_bar"]), m.px(abs(r["gap"]), t),
            ("under" if up else "above") if r["gap"] > 0 else "at", m.px(r["level"], t), r["gap_pct"]))
        f = r.get("forming")
        if f:
            lines.append("The %s bar is still forming (%s so far, closes %s); it does not count until it closes." % (
                m.say_hm(day, f["bar"]), m.px(f["so_far"], t), m.say_hm(day, f["closes_at"])))
        lines.append("Entries allowed %s to %s." % (m.say_hm(day, r["no_entries_before"]), m.say_hm(day, r["no_entries_after"])))
        if r.get("option_preview"):
            lines.append(r["option_preview"])
    elif st == "expired":
        lines.append("EXPIRED  " + r["reason"] + ". No entry today on this setup.")
    return "\n".join(lines)


def entry_name(symbol, interval, direction="up"):
    """One file per symbol, bar size and direction: a call watch and a put
    watch on the same index never overwrite each other."""
    return "%s-%dm%s.json" % (symbol.replace("&", "_").replace(":", "_"), interval,
                              "-down" if direction == "down" else "")


def write_entry(r, inst):
    """Save the trigger twice: trader-india/entries/SYMBOL-5m.json (one per
    symbol and bar size, so several watches never overwrite each other) and
    trader-india/entry.json (the latest, for /india-exit)."""
    doc = dict(r)
    doc.update(name=inst["name"], exchange=inst["exchange"], point_value=inst["point_value"],
               qty_unit=inst["qty_unit"], unit=inst["unit"], expiry=inst.get("expiry"), key=inst["key"],
               kind=inst.get("kind"), lot_size=inst.get("lot_size"))
    name = entry_name(r["symbol"], r["interval"], r.get("direction", "up"))
    doc["saved_as"] = "entries/" + name
    m.write_json(m.path("entries", name), doc)
    m.write_json(m.path("entry.json"), doc)
    r["saved_as"] = doc["saved_as"]


def saved_trigger(symbol, interval, day, or_start, direction="up"):
    """A trigger already saved today for this symbol, bar size, direction and range start."""
    doc = m.read_json(m.path("entries", entry_name(symbol, interval, direction)), None)
    if doc and doc.get("date") == day.isoformat() and doc.get("status") == "triggered" and doc.get("or_start") == or_start:
        return doc
    return None


def notify_trigger(r, inst, cfg):
    day = dt.date.fromisoformat(r["date"])
    o = r.get("option") or {}
    up = r.get("direction", "up") == "up"
    what = "%s: buy %s" % (r["symbol"], o["symbol"]) if o.get("symbol") else r["symbol"]
    m.notify("Entry: %s (%d-min)" % (what, r["interval"]),
             "%s: %s closed %s %s. Nothing was placed: /india-exit next." % (
                 m.say_hm(day, r["trigger_time"]), m.px(r["price"], inst["tick"]),
                 "above" if up else "below", m.px(r["level"], inst["tick"])), cfg)


# --------------------------------------------------------------------------
# Commands

def intervals_of(text, allow_many):
    vals = []
    for x in str(text or "5").split(","):
        x = x.strip()
        if x not in ("1", "5"):
            raise m.TraderError("--interval %s: use 1 or 5 (minutes)%s" % (x, ", or both as 1,5" if allow_many else ""))
        vals.append(int(x))
    if len(vals) > 1 and not allow_many:
        raise m.TraderError("check takes one --interval (1 or 5); watch takes several, e.g. --interval 1,5")
    return sorted(set(vals))


def check_one(sym, interval, a, cfg, now, write=False):
    inst = m.resolve(sym, now.date(), cfg, contract=a.contract, next_month=a.next)
    typ, direction = option_side(a, inst)
    ors, note = or_start_for(a.or_start, inst, now.date())
    bars, src = m.intraday_bars(inst, interval, a.offline)
    r = evaluate(inst, bars, now, cfg, a.setup, a.level, interval, a.or_minutes, a.min_volume_x, src, ors, direction)
    if note:
        r["or_note"] = note
    if typ:
        r["option_type"] = typ
        if r["status"] == "triggered":
            attach_option(r, inst, typ, a, cfg, now)
        elif r["status"] in ("waiting", "forming"):
            r["option_preview"] = preview_option(inst, r, typ, a, cfg, now)
    if write and r["status"] == "triggered":
        write_entry(r, inst)
    return r, inst


def cmd_check(a, cfg):
    now = m.now_ist(a.now)
    interval = intervals_of(a.interval, False)[0]
    r, inst = check_one(a.symbol, interval, a, cfg, now, write=a.write)
    if a.json:
        print(json.dumps(r, indent=2, default=str))
    else:
        print(render(r, inst))
        if r.get("saved_as"):
            print("Saved to %s (and entry.json)." % m.shown(m.path(r["saved_as"])))
    return r


def resume_line(rest, a):
    return "Still watching: %s. Resume with: entry.py watch %s --interval %s%s%s%s%s" % (
        ", ".join("%s %d-min" % (q["inst"]["symbol"], q["iv"]) for q in rest),
        ",".join(sorted({q["text"] for q in rest})), ",".join(str(i) for i in sorted({q["iv"] for q in rest})),
        " --or-start %s" % a.or_start if a.or_start else "", " --option %s" % a.option if a.option else "",
        " --strike %s" % a.strike if a.strike else "", " --until %s" % a.until if a.until else "")


def fetch_with_deadline(inst, interval, offline, seconds=90):
    """intraday_bars, but never stuck: a request that hangs (a stalled
    connection, a slow name lookup) is given up after `seconds` and the
    watch simply tries again at the next bar."""
    if offline:
        return m.intraday_bars(inst, interval, offline)
    import concurrent.futures as cf
    ex = cf.ThreadPoolExecutor(max_workers=1)
    fut = ex.submit(m.intraday_bars, inst, interval, None)
    try:
        return fut.result(timeout=seconds)
    except cf.TimeoutError:
        raise m.TraderError("Upstox did not answer within %d seconds" % seconds)
    finally:
        ex.shutdown(wait=False)


def cmd_watch(a, cfg):
    """Re-check every symbol on every bar size just after each bar closes.
    It stops at the first trigger (so Claude hears about it at once) and
    prints the command that resumes the rest; --keep-going watches on and
    notifies each trigger. With --now or --offline it replays the day."""
    simulated = bool(a.now or a.offline)
    now = m.now_ist(a.now)
    syms = [s.strip() for s in a.symbol.split(",") if s.strip()]
    ivals = intervals_of(a.interval, True)
    pairs = []
    for s in syms:
        inst = m.resolve(s, now.date(), cfg, contract=a.contract, next_month=a.next)
        typ, direction = option_side(a, inst)
        ors, note = or_start_for(a.or_start, inst, now.date())
        sess, rules = m.seg_rules(cfg, inst["segment"], now.date())
        if sess["kind"] == "closed":
            print("%s: %s is closed today (%s)." % (inst["symbol"], inst["segment"], sess["why"]))
            continue
        for iv in ivals:
            prev = saved_trigger(inst["symbol"], iv, now.date(), ors or sess["open"], direction)
            if prev and not simulated:
                print("%s %d-min: already triggered today at %s (%s); not watched again." % (
                    inst["symbol"], iv, m.say_hm(now.date(), prev["trigger_time"]), prev.get("saved_as")))
                continue
            pairs.append({"text": s, "inst": inst, "iv": iv, "typ": typ, "dir": direction, "ors": ors, "note": note,
                          "sess": sess, "until": m.at(now.date(), a.until or rules["no_entries_after"]), "seen": None,
                          "done": False})
            q = pairs[-1]
            q["end"] = min(q["until"], m.at(now.date(), sess["close"]))
    if not pairs:
        print("Nothing left to watch.")
        return 1
    order = []
    for p in pairs:
        if p["inst"]["symbol"] not in order:
            order.append(p["inst"]["symbol"])
    print("Watching %s. Times: %s." % (", ".join(
        "%s (%s)" % (s, "/".join("%d-min" % q["iv"] for q in pairs if q["inst"]["symbol"] == s)) for s in order), m.zone_words()))
    for s in order:
        p = [q for q in pairs if q["inst"]["symbol"] == s][0]
        if p["note"]:
            print("  %s: %s." % (s, p["note"]))
    sys.stdout.flush()
    triggered = []
    while True:
        cache = {}
        for p in pairs:
            if p["done"]:
                continue
            inst = p["inst"]
            # Past the cutoff (or woken late after the computer slept): one last
            # check of the bars up to the cutoff, so a bar that closed at the
            # cutoff, or a breakout during the sleep, is still seen.
            final = now >= p["end"]
            t = min(now, p["end"])
            late = ""
            if final and (now - p["end"]).total_seconds() > 2 * p["iv"] * 60:
                late = m.say(now)
            late_note = (" (checked late, at %s: the computer was asleep or offline)" % late) if late else ""
            ck = (inst["symbol"], p["iv"])
            if ck not in cache:
                try:
                    cache[ck] = fetch_with_deadline(inst, p["iv"], a.offline)
                except m.TraderError as e:
                    print("%s  %s %d-min: no data (%s); trying again next bar" % (m.say(now), inst["symbol"], p["iv"], e))
                    sys.stdout.flush()
                    cache[ck] = None
            if cache[ck] is None:
                if final:
                    print("%s %d-min: stopped at %s; the last bars could not be checked%s." % (
                        inst["symbol"], p["iv"], m.say(p["end"]), late_note))
                    p["done"] = True
                continue
            bars, src = cache[ck]
            r = evaluate(inst, bars, t, cfg, a.setup, a.level, p["iv"], a.or_minutes, a.min_volume_x, src, p["ors"], p["dir"])
            key = (r["status"], r.get("last_bar"))
            if final and r["status"] != "triggered":
                if r["status"] in ("expired", "closed") and t >= m.at(t.date(), r.get("no_entries_after") or "23:59"):
                    print(render(r, inst))
                    if late:
                        print("  Checked late, at %s: the computer was asleep or offline." % late)
                else:
                    print("%s %d-min: stopped at %s without a trigger%s." % (inst["symbol"], p["iv"], m.say(p["end"]), late_note))
                p["done"] = True
                continue
            if key != p["seen"] and r["status"] != "triggered":
                p["seen"] = key
                if r["status"] == "waiting":
                    print("%s  %s %d-min waiting: last close %s (%s bar), level %s" % (
                        m.say(now), inst["symbol"], p["iv"], m.px(r["last_close"], inst["tick"]),
                        m.say_hm(now.date(), r["last_bar"]), m.px(r["level"], inst["tick"])))
                else:
                    print("%s  %s %d-min %s" % (m.say(now), inst["symbol"], p["iv"], r["status"]))
                sys.stdout.flush()
            if r["status"] == "triggered":
                if p["typ"]:
                    try:
                        attach_option(r, inst, p["typ"], a, cfg, now)
                    except m.TraderError as e:
                        r["option"] = {"error": str(e)}
                if p["note"]:
                    r["or_note"] = p["note"]
                write_entry(r, inst)
                print(render(r, inst))
                if late:
                    print("  Found late, at %s: the computer was asleep or offline. The price has moved since;"
                          " a late entry is a different trade." % late)
                print("Saved to %s." % m.shown(m.path(r["saved_as"])))
                sys.stdout.flush()
                if not simulated:
                    notify_trigger(r, inst, cfg)
                p["done"] = True
                triggered.append(p)
                if not a.keep_going:
                    rest = [q for q in pairs if not q["done"]]
                    if rest:
                        print(resume_line(rest, a))
                    return 0
                continue
            if r["status"] in ("expired", "closed"):
                print(render(r, inst))
                p["done"] = True
        if all(p["done"] for p in pairs):
            return 0 if triggered else 1
        # next wake: 20 seconds after the next close among the bar sizes still watched
        nxt = None
        for p in pairs:
            if p["done"]:
                continue
            step = p["iv"] * 60
            open_dt = m.at(now.date(), p["ors"] or p["sess"]["open"])  # the range start is on the bar grid
            if now < open_dt:  # started early (overnight, or before a later range): first look after its first bar
                cand = open_dt + dt.timedelta(seconds=step + (0 if simulated else 20))
            else:
                k = int((now - open_dt).total_seconds() // step) + 1
                cand = open_dt + dt.timedelta(seconds=k * step + (0 if simulated else 20))
            nxt = cand if nxt is None or cand < nxt else nxt
        if simulated:
            now = nxt
        else:
            # short naps against the wall clock: a long sleep() can oversleep
            # when the computer sleeps, and a bar would be missed
            while True:
                left = (nxt - m.now_ist()).total_seconds()
                if left <= 0:
                    break
                time.sleep(min(60.0, max(1.0, left)))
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
    interval = intervals_of(a.interval, False)[0]
    trig = 0
    for h in wl["hits"][: a.limit]:
        sym = ("MCX:" if h.get("segment") == "MCX" else "") + h["symbol"]
        direction = h.get("direction", "up")
        try:
            inst = m.resolve(sym, now.date(), cfg)
            ors, _ = or_start_for(a.or_start, inst, now.date())
            bars, src = m.intraday_bars(inst, interval, a.offline)
            r = evaluate(inst, bars, now, cfg, "orb", None, interval, a.or_minutes, a.min_volume_x, src, ors, direction)
        except m.TraderError as e:
            print("%-12s error: %s" % (h["symbol"], e))
            continue
        tag = "" if direction == "up" else " (down, for a put)"
        if r["status"] == "triggered":
            trig += 1
            print("%-12s TRIGGERED %s at %s (range %s %s)%s" % (
                h["symbol"], m.say_hm(now.date(), r["trigger_time"]), m.px(r["price"], inst["tick"]),
                "high" if direction == "up" else "low", m.px(r["level"], inst["tick"]), tag))
        elif r["status"] == "waiting":
            print("%-12s waiting  last %s, level %s (%+.2f%%)%s" % (h["symbol"], m.px(r["last_close"], inst["tick"]),
                                                                  m.px(r["level"], inst["tick"]), r["gap_pct"], tag))
        else:
            print("%-12s %s" % (h["symbol"], r["status"]))
        if not a.offline:
            time.sleep(0.2)
    return 0 if trig else 1


def cmd_list(a, cfg):
    now = m.now_ist(a.now)
    d = m.path("entries")
    rows = []
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        doc = m.read_json(os.path.join(d, f), None) or {}
        if doc.get("date") == now.date().isoformat() and doc.get("status") == "triggered":
            rows.append(doc)
    if not rows:
        print("No triggers saved today in %s." % m.shown(d))
        return 1
    rows.sort(key=lambda x: x["trigger_time"])
    print("Today's triggers (times: %s):" % m.zone_words())
    for r in rows:
        o = r.get("option") or {}
        print("  %-20s %d-min  %s at %s%s   -> exit.py plan --from %s%s" % (
            r["symbol"], r["interval"], m.say_hm(now.date(), r["trigger_time"]), m.px(r["price"], r.get("tick") or 0.05),
            ", buy %s at %s" % (o["symbol"], m.px(o["premium"], o.get("tick") or 0.05)) if o.get("premium") else "",
            r["symbol"], " --interval %d" % r["interval"] if len([x for x in rows if x["symbol"] == r["symbol"]]) > 1 else ""))
    return 0


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Entry Timer: NSE stocks, NSE and MCX options and MCX futures. You only ever buy.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("check", "watch", "watchlist", "list"):
        s = sub.add_parser(name)
        s.add_argument("--now", help='pin the clock, "YYYY-MM-DD HH:MM" IST')
        s.add_argument("--config")
        if name == "list":
            continue
        if name != "watchlist":
            s.add_argument("symbol", help="a symbol, an option, or (watch) several: CRUDEOILM,GOLDM")
            s.add_argument("--setup", choices=("orb", "level"), default="orb")
            s.add_argument("--level", type=float)
            s.add_argument("--contract", help="an MCX contract, e.g. CRUDEOIL27JANFUT")
            s.add_argument("--next", action="store_true", help="MCX: the next contract month")
            s.add_argument("--option", help="CE or PE: buy an option on this NSE stock or index, or MCX commodity, when it triggers")
            s.add_argument("--strike", help="atm (default), itm1, otm1, ... or a strike price")
            s.add_argument("--expiry", help="near (default), next, or YYYY-MM-DD")
            s.add_argument("--option-offline", help="saved option bars (a file or a folder of SYMBOL.json)")
        else:
            s.add_argument("--limit", type=int, default=30)
        s.add_argument("--interval", default="5", help="bar minutes: 1 or 5 (watch: 1,5 for both)")
        s.add_argument("--or-minutes", type=int)
        s.add_argument("--or-start", help="start the opening range at HH:MM IST, or us-open (MCX: the US open of "
                       "that commodity, which moves with US daylight saving time)")
        s.add_argument("--min-volume-x", type=float)
        s.add_argument("--offline", help="saved bars: Upstox or Yahoo JSON (.gz ok), pasted .csv/.txt, or a folder of SYMBOL.json")
        s.add_argument("--json", action="store_true")
        s.add_argument("--write", action="store_true")
        if name == "watch":
            s.add_argument("--until", help="stop at HH:MM IST (default: your no-new-entries time)")
            s.add_argument("--keep-going", action="store_true", help="keep watching after a trigger (each one notifies)")
    a = p.parse_args(argv)
    cfg = m.load_config(a.config)
    if a.cmd == "check":
        r = cmd_check(a, cfg)
        return 0 if r["status"] == "triggered" else 1
    if a.cmd == "watch":
        return cmd_watch(a, cfg)
    if a.cmd == "list":
        return cmd_list(a, cfg)
    return cmd_watchlist(a, cfg)


if __name__ == "__main__":
    m.run(main)
