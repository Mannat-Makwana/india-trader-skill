#!/usr/bin/env python3
"""india-timemachine: replays a plan before you risk a rupee.

  timemachine.py run                      trader-india/plan.json, 10,000 replays, seed 19
  timemachine.py run --write              also save trader-india/timemachine.json
  timemachine.py run --until 15:10        end each replay at that time (default: the plan's flat-by)
  timemachine.py run --symbol RELIANCE --date 2026-12-11 --entry 1284.10 --stop 1276.40 \\
      --target 1299.50 --entry-time 09:40
  timemachine.py chart                    ASCII fan chart of the saved run

How: it keeps the instrument's FULL past sessions (every 5-minute bar from
the open to the close, 60 calendar days of Upstox bars), turns each bar into
four ratios to the bar before (open, high, low, close over the previous
close), then rebuilds the rest of the plan's day 10,000 times: at each time
of day it draws a past bar from the same time (plus or minus 2 bars) and
scales it to the current price. Stop first, then target, on every bar; a bar
that touches both counts as the stop. Then it re-runs the plan's own rule on
every one of those real sessions. A simulation, not a prediction.

Options: the replays move the UNDERLYING (the stock or index that
triggered) and reprice the option with Black-Scholes at every bar, at the
entry's implied volatility, with the time left to expiry shrinking bar by
bar: the premium stop and target become underlying levels that drift with
time decay. Volatility is held fixed, which real premiums do not do.
"""

import argparse
import bisect
import datetime as dt
import json
import os
import random
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(_HERE, "india-core"), os.path.join(_HERE, "..", "india-core")]  # bundled copy first (claude.ai)
import indiacore as m  # noqa: E402

STEP = 5
MIN_SESSIONS = 20


def minute_of(d):
    return d.hour * 60 + d.minute


def full_sessions(bars, segment, cfg, before):
    """{date: [bars]} of complete normal sessions before `before`."""
    by = {}
    for b in bars:
        by.setdefault(b[0].date(), []).append(b)
    out = {}
    for d in sorted(by):
        if d >= before:
            continue
        s = m.session(segment, d, cfg)
        if s["kind"] != "normal":
            continue
        o, c = m.at(d, s["open"]), m.at(d, s["close"])
        day = m.on_grid([b for b in by[d] if o <= b[0] < c], STEP, o)
        expected = int((c - o).total_seconds() // (STEP * 60))
        if len(day) == expected:
            out[d] = day
    return out


def build_pool(sessions, window):
    """{minute of day: [(ro, rh, rl, rc), ...]} including the +-window
    neighbours, from bar-to-bar ratios inside each session."""
    raw = {}
    for d, day in sessions.items():
        for i in range(1, len(day)):
            pc = day[i - 1][4]
            b = day[i]
            raw.setdefault(minute_of(b[0]), []).append((b[1] / pc, b[2] / pc, b[3] / pc, b[4] / pc))
    keys = sorted(raw)
    pool = {}
    for k in keys:
        acc = []
        for j in range(-window, window + 1):
            acc.extend(raw.get(k + j * STEP, ()))
        pool[k] = acc
    return pool, keys


def draw_list(pool, keys, minute):
    if minute in pool and pool[minute]:
        return pool[minute]
    i = bisect.bisect_left(keys, minute)  # nearest slot that exists (e.g. 23:35 in a US-summer pool)
    cands = [keys[j] for j in (i - 1, i) if 0 <= j < len(keys)]
    best = min(cands, key=lambda k: abs(k - minute))
    return pool[best]


def percentile(sorted_vals, q):
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * q / 100.0
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def simulate(plan, pool, keys, start_min, end_min, replays, seed, levels=None, value_r=None, direction="up", start=None):
    """levels: per bar, (stop, target) on the replayed chart (default: the
    plan's own, every bar). value_r: price at the end -> R (default: from the
    plan's entry and risk). direction "down": stop above, target below."""
    entry, stop, target = plan["entry"], plan["stop"], plan["target"]
    risk = entry - stop
    slots = list(range(start_min, end_min, STEP))
    if not slots:
        raise m.TraderError("no 5-minute bars left between the entry and the end of the replay")
    if levels is None:
        levels = [(stop, target)] * len(slots)
    if value_r is None:
        value_r = lambda px_: (px_ - entry) / risk  # noqa: E731
    up = direction == "up"
    p0 = entry if start is None else start
    lists = [draw_list(pool, keys, s) for s in slots]
    rng = random.Random(seed)
    tgt = stp = nei = green = 0
    rs, closes = [], []
    band_vals = [[] for _ in slots]
    samples = []
    for n in range(replays):
        p = p0
        out = None
        path = [p] if n < 160 else None
        for k, lst in enumerate(lists):
            ro, rh, rl, rc = lst[rng.randrange(len(lst))]
            lo, hi = p * rl, p * rh
            p_next = p * rc
            s_k, t_k = levels[k]
            if (lo <= s_k) if up else (hi >= s_k):
                out = "stop"
            elif (hi >= t_k) if up else (lo <= t_k):
                out = "target"
            if out:
                p = s_k if out == "stop" else t_k
                if path is not None:
                    path.append(p)
                for kk in range(k, len(slots)):
                    band_vals[kk].append(p)
                break
            p = p_next
            band_vals[k].append(p)
            if path is not None:
                path.append(p)
        if out == "target":
            tgt += 1
            r = plan["target_r"] if plan.get("target_r") else (target - entry) / risk
            green += 1
        elif out == "stop":
            stp += 1
            r = -1.0
        else:
            nei += 1
            r = value_r(p)
            if r > 0:
                green += 1
        rs.append(r)
        closes.append(p)
        if path is not None:
            samples.append([round(x, 4) for x in path])
    closes.sort()
    bands = []
    for k, vals in enumerate(band_vals):
        vals.sort()
        bands.append({"t": "%02d:%02d" % ((slots[k] + STEP) // 60, (slots[k] + STEP) % 60),
                      **{"p%d" % q: round(percentile(vals, q), 4) for q in (5, 25, 50, 75, 95)}})
    lo_c, hi_c = closes[0], closes[-1]
    bins = 24
    width = (hi_c - lo_c) / bins if hi_c > lo_c else 1
    hist = [0] * bins
    for c in closes:
        hist[min(bins - 1, int((c - lo_c) / width))] += 1
    N = float(replays)
    return {"replays": replays, "seed": seed, "bars": len(slots), "start": "%02d:%02d" % (start_min // 60, start_min % 60),
            "until": "%02d:%02d" % (end_min // 60, end_min % 60),
            "target_first": round(tgt / N * 100, 1), "stop_first": round(stp / N * 100, 1),
            "neither": round(nei / N * 100, 1), "green": round(green / N * 100, 1),
            "avg_r": round(sum(rs) / N, 3), "close_median": round(percentile(closes, 50), 4),
            "close_p5": round(percentile(closes, 5), 4), "close_p95": round(percentile(closes, 95), 4),
            "bands": bands, "samples": samples, "histogram": {"low": lo_c, "width": width, "counts": hist}}


def day_stop(plan, d_or_hi, d_or_lo, entry, bars_before, up=True):
    rule = plan.get("stop_rule") or "or-mid"
    tick = plan["tick"]
    s = 1 if up else -1
    if rule == "or-mid":
        raw = (d_or_hi + d_or_lo) / 2.0
    elif rule in ("or-low", "or-high", "or-far"):
        raw = d_or_lo if up else d_or_hi
    elif rule.startswith("pct:"):
        raw = entry * (1 - s * float(rule[4:]) / 100.0)
    elif rule.startswith("atr:"):
        a = m.atr(bars_before, 14)
        if a is None:
            return None
        raw = entry - s * float(rule[4:]) * a
    else:  # price:X -> the same percent distance as the plan
        raw = entry * (1 - s * plan["risk_pct"] / 100.0)
    return m.to_tick(raw, tick, "down" if up else "up")


def history(plan, sessions, cfg, until_hm):
    """The plan's rule on each real past session (for an option: the
    underlying's moves, in the underlying's R)."""
    if plan.get("setup") != "orb" or plan.get("or_minutes") is None or str(plan.get("stop_rule", "")).startswith("prem:"):
        return None
    up = plan.get("direction", "up") == "up"
    seg = plan["segment"]
    orm = int(plan["or_minutes"])
    fired = tgt = stp = nei = 0
    rs = []
    days = []
    for d, day in sorted(sessions.items()):
        s, rules = m.seg_rules(cfg, seg, d)
        o = m.at(d, plan.get("or_start") or s["open"])
        or_end = o + dt.timedelta(minutes=orm)
        rng = [b for b in day if o <= b[0] < or_end]
        if len(rng) < orm // STEP:
            continue
        hi, lo = max(b[2] for b in rng), min(b[3] for b in rng)
        first = max(or_end, m.at(d, rules["no_entries_before"]))
        last = m.at(d, rules["no_entries_after"])
        until = m.at(d, until_hm)
        ent = None
        for i, b in enumerate(day):
            ct = b[0] + dt.timedelta(minutes=STEP)
            if b[0] < or_end or ct < first:
                continue
            if ct > last:
                break
            if (b[4] > hi) if up else (b[4] < lo):
                ent = (i, b[4])
                break
        if not ent:
            continue
        i, price = ent
        stop = day_stop(plan, hi, lo, price, day[: i + 1], up)
        if stop is None or ((stop >= price) if up else (stop <= price)):
            continue
        risk = abs(price - stop)
        target = m.to_tick(price + (1 if up else -1) * plan["target_r"] * risk, plan["tick"], "half")
        fired += 1
        out, r, last_c = None, None, price
        for b in day[i + 1:]:
            if b[0] >= until:
                break
            if (b[3] <= stop) if up else (b[2] >= stop):
                out, r = "stop", -1.0
                break
            if (b[2] >= target) if up else (b[3] <= target):
                out, r = "target", float(plan["target_r"])
                break
            last_c = b[4]
        if out is None:
            out, r = "neither", (1 if up else -1) * (last_c - price) / risk
        tgt += out == "target"
        stp += out == "stop"
        nei += out == "neither"
        rs.append(r)
        days.append({"date": d.isoformat(), "entry": price, "stop": stop, "target": target, "outcome": out, "r": round(r, 3)})
    return {"sessions": len(sessions), "fired": fired, "target": tgt, "stop": stp, "neither": nei,
            "avg_r": round(sum(rs) / len(rs), 3) if rs else None, "days": days}


def verdict(mc, target_r):
    t, s = mc["target_first"], mc["stop_first"]
    hit = t + s
    lines = []
    if hit <= 0:
        lines.append("No replay reached the stop or the target by %s: the price at %s decides everything." % (mc["until"], mc["until"]))
        return lines, "none"
    share = t / hit * 100
    need = 100.0 / (1 + float(target_r))
    diff = share - need
    if abs(diff) < 5:
        head = "Close to a coin flip" if abs(float(target_r) - 1) < 1e-9 else "Close to break-even"
        lean = "even"
        lines.append("%s: target first %.1f %% vs stop first %.1f %% (at %gR the target needs %.0f %% of the replays that hit a side; it got %.0f %%)."
                     % (head, t, s, float(target_r), need, share))
    else:
        side = "target" if diff > 0 else "stop"
        strength = "Strongly toward" if abs(diff) >= 15 else "Leans toward"
        lean = side
        lines.append("%s the %s: target first %.1f %% vs stop first %.1f %% (at %gR the target needs %.0f %% of the replays that hit a side; it got %.0f %%)."
                     % (strength, side, t, s, float(target_r), need, share))
    if mc["neither"] > 40:
        lines.append("%.1f %% of the replays hit neither by %s; the price at %s decides those." % (mc["neither"], mc["until"], mc["until"]))
    if (lean == "target" and mc["avg_r"] < 0) or (lean == "stop" and mc["avg_r"] > 0):
        lines.append("Average R is %+.3f, the other way, because of the replays that hit neither." % mc["avg_r"])
    return lines, lean


def load_plan(a, cfg):
    if a.symbol:
        need = [a.date, a.entry, a.stop, a.target, a.entry_time]
        if None in need:
            raise m.TraderError("with --symbol give --date, --entry, --stop, --target and --entry-time")
        inst = m.resolve(a.symbol, dt.date.fromisoformat(a.date), cfg, contract=a.contract)
        risk = a.entry - a.stop
        if risk <= 0:
            raise m.TraderError("the stop must be under the entry for a long")
        s, rules = m.seg_rules(cfg, inst["segment"], dt.date.fromisoformat(a.date))
        return {"symbol": inst["symbol"], "segment": inst["segment"], "contract": inst["contract"], "key": inst["key"],
                "tick": inst["tick"], "point_value": inst["point_value"], "date": a.date, "setup": "orb" if a.or_minutes else "level",
                "or_minutes": a.or_minutes, "or_start": None, "entry": a.entry, "stop": a.stop, "target": a.target,
                "target_r": round((a.target - a.entry) / risk, 4), "entry_time": a.entry_time, "stop_rule": "price:%g" % a.stop,
                "risk_pct": round(risk / a.entry * 100, 4), "flat_by": (rules or {}).get("flat_by")}, inst
    plan = m.read_json(m.path("plan.json"), None)
    if not plan:
        raise m.TraderError("no %s: run /india-exit first, or give the plan as flags" % m.shown(m.path("plan.json")))
    day = dt.date.fromisoformat(plan["date"])
    u = plan.get("underlying")
    if u:  # an option: replay the stock or index that triggered it
        return plan, m.resolve(u["symbol"], day, cfg, contract=u.get("contract") if u.get("segment") == "MCX" else None)
    return plan, m.instrument_for(plan["symbol"], plan["segment"], day, cfg, contract=plan.get("contract"))


def option_setup(plan, slots, day):
    """Per bar: the underlying prices where the option would be at its stop
    and its target (time decay moves them), and the end-of-day valuation."""
    u, o = plan["underlying"], plan["option"]
    if not o.get("iv"):
        raise m.TraderError("the plan has no implied volatility to reprice the option with")
    K, iv, rf, typ = float(o["strike"]), float(o["iv"]), float(o.get("risk_free") or 0.06), o["type"]
    fut, gap = bool(plan.get("on_future")), float(u.get("gap") or 0.0)  # MCX: Black-76 on the option's own future
    up = typ == "CE"
    far = float("inf") if up else -float("inf")
    levels = []
    for sl in slots:
        T = m.years_to_expiry(m.at(day, "%02d:%02d" % ((sl + STEP) // 60, (sl + STEP) % 60)), plan["expiry"],
                              plan.get("expiry_time"))
        us = m.underlying_at(plan["stop"], u["entry"] + gap, K, T, rf, iv, typ, fut)
        ut = m.underlying_at(plan["target"], u["entry"] + gap, K, T, rf, iv, typ, fut)
        levels.append((us - gap if us is not None else -far, ut - gap if ut is not None else far))
    T_end = m.years_to_expiry(m.at(day, "%02d:%02d" % ((slots[-1] + STEP) // 60, (slots[-1] + STEP) % 60)), plan["expiry"],
                              plan.get("expiry_time"))
    risk = plan["entry"] - plan["stop"]

    def value_r(px_):
        return (m.bs_price(px_ + gap, K, T_end, rf, iv, typ, fut) - plan["entry"]) / risk
    return levels, value_r, "up" if up else "down", T_end, (K, iv, rf, typ, fut, gap)


def cmd_run(a, cfg):
    plan, inst = load_plan(a, cfg)
    if not plan.get("entry_time"):
        raise m.TraderError("the plan has no entry time (planned ahead): give --entry-time HH:MM, the close time of the entry bar")
    day = dt.date.fromisoformat(plan["date"])
    sess = m.session(plan["segment"], day, cfg)
    if sess["kind"] == "closed":
        raise m.TraderError("%s is closed on %s (%s)" % (plan["segment"], plan["date"], sess["why"]))
    until_hm = a.until or plan.get("flat_by") or sess["close"]
    if m.hm(until_hm) > m.hm(sess["close"]):
        until_hm = sess["close"]
    bars, src = m.history_bars(inst, 60, 5, day, a.offline)
    entry_dt = m.at(day, plan["entry_time"])
    if (entry_dt - m.at(day, sess["open"])).total_seconds() % (STEP * 60):
        raise m.TraderError("the entry time %s is not on the 5-minute grid" % plan["entry_time"])
    entry_bar = [b for b in bars if b[0] == entry_dt - dt.timedelta(minutes=STEP)]
    now = m.now_ist(a.now)
    if not entry_bar or entry_dt > now:
        raise m.TraderError("the entry bar (%s, closing %s) is not in the data: a wrong date, a bar not closed yet, or a future day"
                            % (m.clock(entry_dt - dt.timedelta(minutes=STEP)), plan["entry_time"]))
    sessions = full_sessions(bars, plan["segment"], cfg, day)
    if len(sessions) < MIN_SESSIONS:
        raise m.TraderError("only %d full sessions before %s in the data (need %d): too few for a fair pool"
                            % (len(sessions), plan["date"], MIN_SESSIONS))
    pool, keys = build_pool(sessions, a.window)
    start_min, end_min = minute_of(entry_dt), minute_of(m.at(day, until_hm))
    if plan.get("underlying"):
        u = plan["underlying"]
        slots = list(range(start_min, end_min, STEP))
        if not slots:
            raise m.TraderError("no 5-minute bars left between the entry and the end of the replay")
        levels, value_r, direction, T_end, bs = option_setup(plan, slots, day)
        mc = simulate(plan, pool, keys, start_min, end_min, a.replays, a.seed, levels, value_r, direction, u["entry"])
        K, iv, rf, typ, fut, gap = bs
        mc["premium_median"] = round(m.bs_price(mc["close_median"] + gap, K, T_end, rf, iv, typ, fut), 2)
        mc["premium_p5"] = round(m.bs_price(mc["close_p5" if typ == "CE" else "close_p95"] + gap, K, T_end, rf, iv, typ, fut), 2)
        mc["premium_p95"] = round(m.bs_price(mc["close_p95" if typ == "CE" else "close_p5"] + gap, K, T_end, rf, iv, typ, fut), 2)
        ur = abs(u["target"] - u["entry"]) / abs(u["entry"] - u["stop"]) if u.get("stop") and u.get("target") else plan["target_r"]
        hplan = dict(plan, segment=u["segment"], tick=u["tick"], target_r=round(ur, 4), direction=u["direction"],
                     risk_pct=abs(u["entry"] - u["stop"]) / u["entry"] * 100 if u.get("stop") else plan["risk_pct"])
        hist = history(hplan, sessions, cfg, until_hm)
    else:
        mc = simulate(plan, pool, keys, start_min, end_min, a.replays, a.seed)
        hist = history(plan, sessions, cfg, until_hm)
    lines, lean = verdict(mc, plan["target_r"])
    doc = {"plan": plan, "mc": mc, "history": hist, "verdict": lines, "lean": lean, "source": src,
           "pool": {"sessions": len(sessions), "first": min(sessions).isoformat(), "last": max(sessions).isoformat(),
                    "window_bars": a.window}}
    if a.write:
        m.write_json(m.path("timemachine.json"), doc)
    if a.json:
        slim = dict(doc, mc={k: v for k, v in mc.items() if k not in ("samples", "bands")})
        print(json.dumps(slim, indent=2, default=str))
    else:
        print(render(doc))
    return 0


def render(doc):
    p, mc, h = doc["plan"], doc["mc"], doc["history"]
    t = p["tick"]
    day = dt.date.fromisoformat(p["date"])
    u = p.get("underlying")
    out = ["%s replays of the rest of the session, %s to %s (%d five-minute bars), seed %d." % (
        "{:,}".format(mc["replays"]), m.say_hm(day, mc["start"]), m.say_hm(day, mc["until"]), mc["bars"], mc["seed"]),
        "Plan: %s %s, bought at %s, stop %s, target %s (%gR). Pool: %d full %s sessions of %s, %s to %s (%s)." % (
            p["symbol"], p["date"], m.px(p["entry"], t), m.px(p["stop"], t), m.px(p["target"], t), p["target_r"],
            doc["pool"]["sessions"], u["segment"] if u else p["segment"], u["symbol"] if u else p["symbol"],
            doc["pool"]["first"], doc["pool"]["last"], doc["source"]),
        "  target first   %5.1f %%" % mc["target_first"],
        "  stop first     %5.1f %%" % mc["stop_first"],
        "  neither        %5.1f %%   still open at %s" % (mc["neither"], mc["until"]),
        "  green          %5.1f %%   target first, or above the entry at %s" % (mc["green"], mc["until"]),
        "  %s at %s: median %s, 90 %% of replays between %s and %s." % (
            u["symbol"] if u else "Price", mc["until"], m.px(mc["close_median"], u["tick"] if u else t),
            m.px(mc["close_p5"], u["tick"] if u else t), m.px(mc["close_p95"], u["tick"] if u else t)),
        "  Average R: %+.3f" % mc["avg_r"]]
    if u:
        out.insert(2, "Option: the replays move %s and reprice %s with %s at %.1f%% volatility (held fixed), "
                   "time decay included." % (u["symbol"], p["symbol"], "Black-76" if p.get("on_future") else "Black-Scholes",
                                             p["option"]["iv"] * 100))
        out.append("  The option at those %s prices at %s: median %s, 90 %% between %s and %s." % (
            u["symbol"], mc["until"], m.px(mc["premium_median"], t), m.px(mc["premium_p5"], t), m.px(mc["premium_p95"], t)))
    if h is None:
        out.append("History: a level setup has no opening-range rule to re-run on past sessions.")
    elif h["fired"] == 0:
        out.append("History: the same rule never fired on those %d real sessions." % h["sessions"])
    else:
        out.append("History: the same rule on each of those %d real sessions%s fired %d times:" % (
            h["sessions"], " (on %s itself, in its own R)" % u["symbol"] if u else "", h["fired"]))
        out.append("%d target, %d stop, %d neither. Average R %+.3f." % (h["target"], h["stop"], h["neither"], h["avg_r"]))
    out.extend(doc["verdict"])
    out.append("A simulation from the last 60 days of %s's own bars, not a prediction." % (u["symbol"] if u else p["symbol"]))
    return "\n".join(out)


def cmd_chart(a):
    doc = m.read_json(m.path("timemachine.json"), None)
    if not doc:
        raise m.TraderError("no saved run: timemachine.py run --write first")
    p, bands = doc["plan"], doc["mc"]["bands"]
    if p.get("underlying") and p["underlying"].get("stop"):  # an option: the fan is the underlying's
        u = p["underlying"]
        p = dict(p, entry=u["entry"], stop=u["stop"], target=u["target"], tick=u["tick"])
    lo = min([b["p5"] for b in bands] + [p["stop"], p["target"]])
    hi = max([b["p95"] for b in bands] + [p["stop"], p["target"]])
    rows, cols = 18, min(len(bands), 70)
    stepc = max(1, len(bands) // cols)
    picks = bands[::stepc]
    grid = [[" "] * len(picks) for _ in range(rows)]

    def row(v):
        return max(0, min(rows - 1, int(round((hi - v) / (hi - lo) * (rows - 1))))) if hi > lo else 0
    for c, b in enumerate(picks):
        for r in range(row(b["p95"]), row(b["p5"]) + 1):
            grid[r][c] = "."
        for r in range(row(b["p75"]), row(b["p25"]) + 1):
            grid[r][c] = ":"
        grid[row(b["p50"])][c] = "*"
    t = p["tick"]
    for r in range(rows):
        v = hi - (hi - lo) * r / (rows - 1)
        mark = ""
        if row(p["target"]) == r:
            mark = " target"
        if row(p["entry"]) == r:
            mark = " entry"
        if row(p["stop"]) == r:
            mark = " stop"
        print("%10s |%s|%s" % (m.px(v, t), "".join(grid[r]), mark))
    print("%10s  %s%s" % ("", picks[0]["t"], picks[-1]["t"].rjust(max(0, len(picks) - 5))))
    print("* median   : middle 50 %%   . 90 %% of replays   (seed %d)" % doc["mc"]["seed"])
    return 0


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Time Machine: 10,000 replays plus the real history of the rule.")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--replays", type=int, default=10000)
    r.add_argument("--seed", type=int, default=19)
    r.add_argument("--window", type=int, default=2, help="draw from +-N bars of the same time of day")
    r.add_argument("--until", help="HH:MM IST (default: the plan's flat-by time)")
    r.add_argument("--symbol")
    r.add_argument("--contract")
    r.add_argument("--date")
    r.add_argument("--entry", type=float)
    r.add_argument("--stop", type=float)
    r.add_argument("--target", type=float)
    r.add_argument("--entry-time")
    r.add_argument("--or-minutes", type=int)
    r.add_argument("--offline")
    r.add_argument("--now")
    r.add_argument("--write", action="store_true")
    r.add_argument("--json", action="store_true")
    r.add_argument("--config")
    sub.add_parser("chart")
    a = p.parse_args(argv)
    if a.cmd == "chart":
        return cmd_chart(a)
    if a.replays < 100:
        raise m.TraderError("use at least 100 replays")
    return cmd_run(a, m.load_config(a.config))


if __name__ == "__main__":
    m.run(main)
