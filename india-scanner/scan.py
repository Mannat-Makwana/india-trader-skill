#!/usr/bin/env python3
"""india-scanner: the Chart Scanner for NSE stocks, NSE indices and MCX futures.

  scan.py universe                         -> trader-india/universe.txt (NSE stocks + MCX futures)
  scan.py daily                            before the open -> trader-india/watchlist.json
  scan.py daily --segment mcx              only the MCX futures
  scan.py daily --symbols RELIANCE,TCS,INFY
  scan.py orb                              after 9:30 IST -> trader-india/watchlist.json
  scan.py orb --at 10:15 --segment nse
  scan.py daily --segment fno              only stocks with NSE options, plus NIFTY, BANKNIFTY, ...
  scan.py orb --segment fno --direction both   breakouts (calls) AND breakdowns (puts)

Daily setups, on closes: breakout_20d, bull_flag, reclaim_ma20, oversold,
oversold_bounce. Intraday: opening-range breakouts (first completed 5-minute
close above the range high) and, for the F&O list only, breakdowns (the
first close below the range low), which can only be traded by buying a put.

Data: NSE stock list from Upstox's public instrument file; NSE daily and
5-minute closes from Yahoo's spark endpoint (20 symbols a request); the
real highs and lows of each breakout candidate, and every MCX future, from
Upstox's public candles. Free, unofficial, can lag.
"""

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "india-core"), os.path.join(HERE, "..", "india-core"),
                os.path.join(HERE, "..", "india-entry")]  # bundled copies first (claude.ai)
import indiacore as m  # noqa: E402
import entry as entry_mod  # noqa: E402

SPARK_MAX = 20


def fno_lists():
    """(F&O stocks, indices with options), from Upstox's NSE F&O file."""
    u = m.fno_underlyings()
    stocks = sorted(k for k, v in u.items() if v == "stock")
    idx = [k for k in m.INDICES if u.get(k) == "index" or k in ("NIFTY", "BANKNIFTY")]
    return stocks, idx
ETF_NAME = re.compile(r"\b(ETF|AMC|MUTUAL FUND|MF\b|FUND)\b|\bBEES\b", re.I)
ETF_SYM = re.compile(r"(BEES|ETF|IETF|ADD|CASE)$")
MCX_DEFAULT = ["CRUDEOIL", "CRUDEOILM", "NATURALGAS", "NATGASMINI", "GOLD", "GOLDM", "SILVER", "SILVERM", "SILVERMIC",
               "COPPER", "ZINC", "ALUMINIUM", "LEAD", "NICKEL"]


# --------------------------------------------------------------------------
# The universe

def build_universe(include_etfs=False):
    eq = m.instruments("NSE")
    rows = []
    for sym, r in sorted(eq.items()):
        if r.get("type") not in ("NORMAL", ""):
            continue
        if not include_etfs and (ETF_NAME.search(r.get("name") or "") or ETF_SYM.search(sym)):
            continue
        rows.append((sym, r.get("name") or sym))
    return rows


def read_universe():
    p = m.path("universe.txt")
    if not os.path.exists(p):
        return None
    out = []
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and not line.startswith("MCX:"):
                out.append(line.split("|", 1)[0])
    return out


# --------------------------------------------------------------------------
# Setups on daily closes

def rsi(closes, n=14):
    """Wilder's RSI, one value per close from index n on (None before)."""
    if len(closes) <= n:
        return [None] * len(closes)
    gains = [max(0.0, closes[i] - closes[i - 1]) for i in range(1, len(closes))]
    losses = [max(0.0, closes[i - 1] - closes[i]) for i in range(1, len(closes))]
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    out = [None] * (n + 1)
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n, len(gains)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
        out.append(100.0 if al == 0 else 100 - 100 / (1 + ag / al))
    return out[:len(closes)]


def setups(closes):
    """-> list of setup names that match on these daily closes (oldest first)."""
    hits = []
    c = closes
    if len(c) >= 21 and c[-1] > max(c[-21:-1]):
        hits.append("breakout_20d")
    if len(c) >= 16 and c[-16] > 0 and (c[-6] / c[-16] - 1) > 0.10:
        last5 = c[-5:]
        if (max(last5) - min(last5)) / min(last5) <= 0.05:
            hits.append("bull_flag")
    if len(c) >= 21:
        ma_now = sum(c[-20:]) / 20
        ma_prev = sum(c[-21:-1]) / 20
        if c[-2] < ma_prev and c[-1] > ma_now:
            hits.append("reclaim_ma20")
    r = rsi(c)
    if len(r) >= 2 and r[-1] is not None:
        if r[-1] < 30:
            hits.append("oversold")
        if r[-2] is not None and r[-2] < 30 and c[-1] > c[-2]:
            hits.append("oversold_bounce")
    return hits


# --------------------------------------------------------------------------
# Yahoo spark (NSE)

def last_close_from_meta(t, c, meta, interval):
    """Yahoo's daily series leaves the latest session's close empty and puts
    it in meta (regularMarketPrice at regularMarketTime). Without it every
    daily scan is a session behind. Adds that close when its day is missing.
    (During the session the scanner drops today's bar anyway.)"""
    if interval != "1d":
        return
    px, ts = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if not px or not ts:
        return
    when = dt.datetime.fromtimestamp(ts, m.IST)
    if not t or t[-1].date() < when.date():
        t.append(when.replace(hour=9, minute=15, second=0, microsecond=0))
        c.append(float(px))


def spark(symbols, rng, interval, pause):
    """{SYM: {"t": [...], "c": [...], "price", "volume"}} for NSE symbols."""
    out, failed = {}, []
    for i in range(0, len(symbols), SPARK_MAX):
        batch = symbols[i:i + SPARK_MAX]
        ys = ",".join(urllib.parse.quote(s + ".NS", safe="") for s in batch)
        try:
            txt = None
            for host in m.YAHOO_HOSTS:
                try:
                    txt = m.http_get("%s/v7/finance/spark?symbols=%s&range=%s&interval=%s" % (host, ys, rng, interval), tries=2)
                    break
                except m.TraderError:
                    continue
            if txt is None:
                raise m.TraderError("Yahoo spark failed")
            doc = json.loads(txt)
        except (m.TraderError, ValueError):
            failed.extend(batch)
            continue
        for r in (doc.get("spark") or {}).get("result") or []:
            sym = r.get("symbol", "")[:-3]
            resp = (r.get("response") or [None])[0]
            if not resp or not resp.get("timestamp"):
                failed.append(sym)
                continue
            q = (resp.get("indicators") or {}).get("quote") or [{}]
            closes = q[0].get("close") or []
            t, c = [], []
            for ts, cl in zip(resp["timestamp"], closes):
                if cl is not None:
                    t.append(dt.datetime.fromtimestamp(ts, m.IST))
                    c.append(float(cl))
            meta = resp.get("meta") or {}
            last_close_from_meta(t, c, meta, interval)
            out[sym] = {"t": t, "c": c, "price": meta.get("regularMarketPrice"), "volume": meta.get("regularMarketVolume") or 0}
        if pause and i + SPARK_MAX < len(symbols):
            time.sleep(pause)
    return out, failed


# --------------------------------------------------------------------------
# Offline bundles (tests and replays)

def offline_bundle(p, a=None):
    """{SYMBOL: bars} from a folder of SYMBOL-*.json(.gz) or a JSON bundle,
    narrowed to --symbols / --commodities when they are given."""
    out = _offline_bundle(p)
    if a is not None:
        want = {m.parse_symbol(x)[1] for x in ((getattr(a, "symbols", None) or "") + "," +
                                               (getattr(a, "commodities", None) or "")).split(",") if x.strip()}
        if want:
            out = {k: v for k, v in out.items() if k in want}
    return out


def _offline_bundle(p):
    out = {}
    if os.path.isdir(p):
        for f in sorted(os.listdir(p)):
            if f.endswith((".json", ".json.gz")) and not f.startswith(("nse_eq", "mcx_fut")):
                doc = m.read_json(os.path.join(p, f))
                if isinstance(doc, dict) and ("bars" in doc or "data" in doc or "chart" in doc):
                    sym = doc.get("symbol") or re.split(r"[-.]", f)[0]
                    out[sym] = (doc.get("segment") or ("MCX" if sym in m.COMMODITIES else "NSE"), m.bars_from_doc(doc))
        return out
    doc = m.read_json(p)
    for sym, d in doc.items():
        out[sym] = ("MCX" if sym in m.COMMODITIES else "NSE", m.bars_from_doc(d))
    return out


def daily_closes_from_bars(bars, before=None):
    by = {}
    for b in bars:
        if before and b[0].date() >= before:
            continue
        by.setdefault(b[0].date(), []).append(b)
    days = sorted(by)
    return days, [sorted(by[d], key=lambda b: b[0])[-1][4] for d in days], [sum(b[5] for b in by[d]) for d in days]


# --------------------------------------------------------------------------
# daily

def cmd_daily(a, cfg, now):
    seg = a.segment
    hits, scanned, failed, fetched = [], 0, [], 0
    today_open = m.session("NSE", now.date(), cfg)
    in_session = today_open["kind"] != "closed" and m.at(now.date(), m.NSE_OPEN) <= now < m.at(now.date(), m.NSE_CLOSE)
    if a.offline:
        fno = set(fno_lists()[0]) | set(m.INDICES) if seg == "fno" else None
        for sym, (sg, bars) in offline_bundle(a.offline, a).items():
            if fno is not None:
                if sg != "NSE" or sym not in fno:
                    continue
            elif seg != "all" and sg.lower() != seg:
                continue
            days, closes, vols = daily_closes_from_bars(bars, now.date())
            fetched += 1
            scanned += 1
            hs = setups(closes)
            if hs:
                hits.append({"symbol": sym, "segment": sg, "setups": hs, "price": closes[-1],
                             "turnover": closes[-1] * vols[-1] if sg == "NSE" else None, "as_of": days[-1].isoformat()})
    else:
        if seg in ("nse", "all", "fno"):
            syms = pick_symbols(a)
            data, failed = spark(syms, "3mo", "1d", a.pause)
            fetched = len(data)
            for sym, d in data.items():
                t, c = d["t"], d["c"]
                if in_session and t and t[-1].date() == now.date():
                    t, c = t[:-1], c[:-1]  # today's bar is not a close until 15:30
                if len(c) < 21:
                    continue
                price, vol = d["price"] or c[-1], d["volume"] or 0
                turnover = price * vol
                if price < a.min_price or turnover < a.min_turnover_cr * 1e7:
                    continue
                scanned += 1
                hs = setups(c)
                if hs:
                    hits.append({"symbol": sym, "segment": "NSE", "setups": hs, "price": c[-1], "turnover": turnover,
                                 "as_of": t[-1].date().isoformat(), "fno": seg == "fno" or None})
        if seg == "fno":
            for sym in fno_lists()[1]:
                try:
                    inst = m.resolve(sym, now.date(), cfg)
                    bars = m.daily_bars(inst, 150, now.date())
                except m.TraderError:
                    failed.append(sym)
                    continue
                fetched += 1
                bars = [b for b in bars if not (in_session and b[0].date() == now.date())]
                c = [b[4] for b in bars]
                if len(c) < 21:
                    continue
                scanned += 1
                hs = setups(c)
                if hs:
                    hits.append({"symbol": sym, "segment": "NSE", "kind": "index", "fno": True, "setups": hs, "price": c[-1],
                                 "turnover": float("inf"), "as_of": bars[-1][0].date().isoformat()})
                time.sleep(a.pause)
        if seg in ("mcx", "all"):
            for sym in (a.commodities.split(",") if a.commodities else MCX_DEFAULT):
                try:
                    inst = m.resolve("MCX:" + sym, now.date(), cfg)
                    bars = m.daily_bars(inst, 150, now.date())
                except m.TraderError:
                    failed.append(sym)
                    continue
                fetched += 1
                mcx_open = m.session("MCX", now.date(), cfg)
                bars = [b for b in bars if not (b[0].date() == now.date() and mcx_open["kind"] != "closed"
                                                and now < m.at(now.date(), mcx_open["close"]))]
                c = [b[4] for b in bars]
                if len(c) < 21:
                    continue
                scanned += 1
                hs = setups(c)
                if hs:
                    hits.append({"symbol": sym, "segment": "MCX", "contract": inst["contract"], "setups": hs, "price": c[-1],
                                 "turnover": None, "as_of": bars[-1][0].date().isoformat()})
                time.sleep(a.pause)
    hits.sort(key=lambda h: -(h.get("turnover") or 0))
    for h in hits:
        if h.get("turnover") == float("inf"):
            h["turnover"] = None
    doc = {"mode": "daily", "as_of": now.strftime("%Y-%m-%d %H:%M"), "segment": seg, "fetched": fetched, "scanned": scanned,
           "failed": failed, "hits": hits}
    print("Daily scan (%s), closes through the last completed session: fetched %d charts%s; %d passed the liquidity floor "
          "(price >= %s, turnover >= %s crore for NSE stocks); %d matched a rule." % (
              seg.upper(), fetched, " (%d failed or had no data)" % len(failed) if failed else "", scanned,
              m.inr(a.min_price, 0), a.min_turnover_cr, len(hits)))
    by = {}
    for h in hits:
        for s in h["setups"]:
            by.setdefault(s, []).append(h["symbol"])
    for s in ("breakout_20d", "bull_flag", "reclaim_ma20", "oversold", "oversold_bounce"):
        if s in by:
            print("  %-16s %s%s" % (s, ", ".join(by[s][:a.show]), " (+%d more)" % (len(by[s]) - a.show) if len(by[s]) > a.show else ""))
    finish(doc, a)
    return 0 if hits else 1


def pick_symbols(a):
    if getattr(a, "segment", None) == "fno" and not a.symbols and not a.watchlist:
        syms = fno_lists()[0]
        return syms[: a.limit] if a.limit else syms
    if a.symbols:
        return [m.parse_symbol(s)[1] for s in a.symbols.split(",") if s.strip()]
    if a.watchlist:
        wl = m.read_json(a.watchlist, None) or {}
        return [h["symbol"] for h in wl.get("hits", []) if h.get("segment", "NSE") == "NSE"]
    syms = read_universe() or [s for s, _ in build_universe(a.include_etfs)]
    return syms[: a.limit] if a.limit else syms


# --------------------------------------------------------------------------
# orb

def cmd_orb(a, cfg, now):
    if a.at:
        now = m.at(now.date(), a.at)
    seg = a.segment
    dirs = ["up", "down"] if a.direction == "both" else [a.direction]
    if "down" in dirs and seg != "fno":
        raise m.TraderError("a breakdown can only be traded by buying a put: scan it with --segment fno "
                            "(stocks and indices that have NSE options)")
    results, failed, usable, candidates, confirmed, skipped, fetched = [], [], 0, 0, 0, 0, 0
    say_time = m.say(now)

    def check(inst, bars, src):
        """-> the first trigger today in any direction asked for, or the last state."""
        best = None
        for d in dirs:
            r = entry_mod.evaluate(inst, bars, now, cfg, "orb", None, 5, a.or_minutes, None, src, direction=d)
            r["direction"] = d
            if r["status"] == "triggered" and (best is None or best["status"] != "triggered" or r["trigger_time"] < best["trigger_time"]):
                best = r
            elif best is None:
                best = r
        return best

    segs = ["nse", "mcx"] if seg == "all" else [seg]
    ran = 0
    for sg in segs:
        S = "NSE" if sg == "fno" else sg.upper()
        sess, rules = m.seg_rules(cfg, S, now.date())
        if rules is None:
            print("%s is closed today (%s): no opening-range scan." % (S, sess["why"]))
            continue
        orm = a.or_minutes or rules["or_minutes"]
        o = m.at(now.date(), sess["open"])
        first_bar_close = o + dt.timedelta(minutes=orm + 5)
        if now < first_bar_close:
            print("%s: too early. The %d-minute range runs %s to %s and the first bar after it closes at %s." % (
                S, orm, m.say(o), m.say(o + dt.timedelta(minutes=orm)), m.say(first_bar_close)))
            continue
        if now > m.at(now.date(), rules["no_entries_after"]) + dt.timedelta(minutes=5) and not a.offline and not a.at:
            print("%s: after %s, your last time for a new entry: an opening-range setup has expired." % (
                S, m.say_hm(now.date(), rules["no_entries_after"])))
            continue
        ran += 1
        if a.offline:
            fno = set(fno_lists()[0]) | set(m.INDICES) if sg == "fno" else None
            for sym, (s2, bars) in offline_bundle(a.offline, a).items():
                if s2 != S or (fno is not None and sym not in fno):
                    continue
                fetched += 1
                try:
                    inst = m.resolve(("MCX:" if S == "MCX" else "") + sym, now.date(), cfg)
                except m.TraderError as e:
                    failed.append(sym)
                    continue
                r = check(inst, bars, "offline")
                usable += r["status"] in ("triggered", "waiting", "expired")
                if r["status"] == "triggered":
                    results.append((inst, r))
            continue
        if S == "MCX":
            for sym in (a.commodities.split(",") if a.commodities else MCX_DEFAULT):
                try:
                    inst = m.resolve("MCX:" + sym, now.date(), cfg)
                    bars, src = m.intraday_bars(inst, 5)
                except m.TraderError:
                    failed.append(sym)
                    continue
                fetched += 1
                r = check(inst, bars, src)
                usable += r["status"] in ("triggered", "waiting", "expired")
                if r["status"] == "triggered":
                    results.append((inst, r))
                time.sleep(a.pause)
            continue
        # NSE stage 1: spark closes of today's 5-minute bars
        syms = pick_symbols(a)
        data, fl = spark(syms, "1d", "5m", a.pause)
        failed.extend(fl)
        fetched += len(data)
        or_end = o + dt.timedelta(minutes=orm)
        cands = []
        for sym, d in data.items():
            pts = [(t, c) for t, c in zip(d["t"], d["c"]) if t.date() == now.date() and o <= t and t + dt.timedelta(minutes=5) <= now
                   and (t - o).total_seconds() % 300 == 0]
            need = int((now - o).total_seconds() // 300)
            if len(pts) < need or not pts:
                continue  # a missing bar: a halt or a thin stock
            usable += 1
            price = d["price"] or pts[-1][1]
            if price < a.min_price:
                continue
            rng_c = [c for t, c in pts if t < or_end]
            after = [c for t, c in pts if t >= or_end]
            if rng_c and after and (("up" in dirs and max(after) >= max(rng_c)) or ("down" in dirs and min(after) <= min(rng_c))):
                cands.append((price * (d["volume"] or 0), sym))
        cands.sort(reverse=True)
        candidates += len(cands)
        todo = cands if a.max_confirm == 0 else cands[: a.max_confirm]
        skipped += len(cands) - len(todo)
        for _, sym in todo:
            try:
                inst = m.resolve(sym, now.date(), cfg)
                bars, src = m.intraday_bars(inst, 5)
            except m.TraderError:
                failed.append(sym)
                continue
            confirmed += 1
            r = check(inst, bars, src)
            if r["status"] == "triggered":
                results.append((inst, r))
            time.sleep(a.pause)
        if sg == "fno":  # the indices, straight from Upstox (spark has no index 5-minute closes we trust)
            for sym in fno_lists()[1]:
                try:
                    inst = m.resolve(sym, now.date(), cfg)
                    bars, src = m.intraday_bars(inst, 5)
                except m.TraderError:
                    failed.append(sym)
                    continue
                fetched += 1
                r = check(inst, bars, src)
                usable += r["status"] in ("triggered", "waiting", "expired")
                if r["status"] == "triggered":
                    results.append((inst, r))
                time.sleep(a.pause)
    if not ran:
        return 1
    results.sort(key=lambda x: x[1]["trigger_time"])
    hits = [{"symbol": i["symbol"], "segment": i["segment"], "contract": i.get("contract"), "setup": "orb",
             "kind": i.get("kind"), "direction": r.get("direction", "up"), "option": {"up": "CE", "down": "PE"}[r.get("direction", "up")]
             if seg == "fno" else None, "time": r["trigger_time"], "price": r["price"], "or_high": r["or_high"], "or_low": r["or_low"],
             "over_pct": r["over_pct"]} for i, r in results]
    line = "Fetched %d charts%s; %d usable" % (fetched, " (%d failed or had no data)" % len(failed) if failed else "", usable)
    if candidates:
        line += "; %d candidates, %d confirmed with real highs and lows%s" % (
            candidates, confirmed, (" (PARTIAL: %d more not checked, use --max-confirm 0)" % skipped) if skipped else "")
    print(line + ".")
    print("%d of %d usable charts closed %s their opening range by %s:" % (
        len(hits), usable, {"up": "above", "down": "below"}.get(a.direction, "above or below"), say_time))
    for i, r in results[: a.show]:
        d = r.get("direction", "up")
        print("  %s  %-17s %11s  range %s to %s  %s%.2f%% %s%s" % (
            m.say_hm(now.date(), r["trigger_time"]), i["symbol"] + (" (MCX)" if i["segment"] == "MCX" else " (index)" if i.get("kind") == "index" else ""),
            m.px(r["price"], i["tick"]), m.px(r["or_low"], i["tick"]), m.px(r["or_high"], i["tick"]),
            "+" if d == "up" else "-", abs(r["over_pct"]), "over" if d == "up" else "under",
            ("  -> a call (CE)" if d == "up" else "  -> a put (PE)") if seg == "fno" else ""))
    doc = {"mode": "orb", "as_of": now.strftime("%Y-%m-%d %H:%M"), "segment": seg, "fetched": fetched, "usable": usable,
           "candidates": candidates, "confirmed": confirmed, "skipped": skipped, "failed": failed, "hits": hits}
    finish(doc, a)
    return 0 if hits else 1


def finish(doc, a):
    if a.json:
        print(json.dumps(doc, indent=2, default=str))
    if a.no_write:
        return
    m.write_json(m.path("watchlist.json"), doc)  # always replaced, so an old list is never read as today's
    if doc["hits"]:
        print("Wrote %s. A match is a chart that fits a rule, not a buy. Next: /india-news, then /india-entry." %
              m.shown(m.path("watchlist.json")))
    else:
        print("Wrote %s with no hits (the previous watchlist is replaced)." % m.shown(m.path("watchlist.json")))


def cmd_universe(a, cfg, now):
    rows = build_universe(a.include_etfs)
    p = m.path("universe.txt")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("# NSE equities (Upstox instrument file, %s)%s, then MCX non-agri futures\n" % (
            now.date().isoformat(), "" if a.include_etfs else ", ETFs left out"))
        for s, n in rows:
            fh.write("%s|%s\n" % (s, n))
        for s, n in sorted(m.COMMODITIES.items()):
            fh.write("MCX:%s|%s\n" % (s, n))
    print("Wrote %s: %d NSE stocks%s and %d MCX futures." % (m.shown(p), len(rows), "" if a.include_etfs else " (ETFs left out)",
                                                              len(m.COMMODITIES)))
    return 0


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="Chart Scanner: NSE stocks and MCX futures.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("universe", "daily", "orb"):
        s = sub.add_parser(name)
        s.add_argument("--now")
        s.add_argument("--config")
        s.add_argument("--include-etfs", action="store_true")
        if name == "universe":
            continue
        s.add_argument("--segment", choices=("nse", "mcx", "all", "fno"), default="all",
                       help="fno: only stocks with NSE options, plus the indices")
        s.add_argument("--symbols")
        s.add_argument("--commodities", help="MCX list, e.g. CRUDEOIL,GOLDM")
        s.add_argument("--watchlist")
        s.add_argument("--limit", type=int)
        s.add_argument("--min-price", type=float, default=50.0)
        s.add_argument("--min-turnover-cr", type=float, default=10.0 if name == "daily" else 0.0,
                       help="NSE: last session's price x volume, in crore rupees")
        s.add_argument("--pause", type=float, default=0.3)
        s.add_argument("--offline")
        s.add_argument("--no-write", action="store_true")
        s.add_argument("--show", type=int, default=15)
        s.add_argument("--json", action="store_true")
        if name == "orb":
            s.add_argument("--at", help="cut the clock at HH:MM IST")
            s.add_argument("--or-minutes", type=int)
            s.add_argument("--max-confirm", type=int, default=200)
            s.add_argument("--direction", choices=("up", "down", "both"), default="up",
                           help="down / both: breakdowns too, for buying puts (needs --segment fno)")
    a = p.parse_args(argv)
    cfg = m.load_config(a.config)
    now = m.now_ist(a.now)
    if a.cmd == "universe":
        return cmd_universe(a, cfg, now)
    if a.offline:
        a.pause = 0
    return cmd_daily(a, cfg, now) if a.cmd == "daily" else cmd_orb(a, cfg, now)


if __name__ == "__main__":
    m.run(main)
