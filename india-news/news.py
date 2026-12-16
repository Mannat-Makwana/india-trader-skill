#!/usr/bin/env python3
"""india-news: the News Monitor for NSE stocks and MCX commodities.

  news.py --tickers RELIANCE,TCS,MCX:CRUDEOIL     headlines from the last 12 hours, new ones only
  news.py --tickers RELIANCE --hours 24 --all     everything in the window, seen or not
  news.py --watchlist                             every hit in trader-india/watchlist.json
  news.py --tickers GOLDM --no-move               headlines only

Headlines: Google News RSS, India edition (news.google.com/rss, en-IN), one
search per stock (its company name) or commodity (e.g. "crude oil price").
Each item is tagged (results, analyst, deal, corporate action, regulatory,
management, macro, halt), shown in India time, newest first, and never
shown twice (trader-india/state/news.json remembers what you have seen).
The move: how far each one is from the previous close (Upstox candles).
Headlines are not verified facts; open the source before acting on one.
"""

import argparse
import datetime as dt
import email.utils
import hashlib
import html
import os
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(_HERE, "india-core"), os.path.join(_HERE, "..", "india-core")]  # bundled copy first (claude.ai)
import indiacore as m  # noqa: E402

GNEWS = "https://news.google.com/rss/search?q=%s&hl=en-IN&gl=IN&ceid=IN:en"

COMMODITY_QUERY = {
    "CRUDEOIL": "crude oil price", "CRUDEOILM": "crude oil price", "NATURALGAS": "natural gas price",
    "NATGASMINI": "natural gas price", "GOLD": "gold price India", "GOLDM": "gold price India",
    "GOLDGUINEA": "gold price India", "GOLDPETAL": "gold price India", "GOLDTEN": "gold price India",
    "SILVER": "silver price India", "SILVERM": "silver price India", "SILVERMIC": "silver price India",
    "SILVER100": "silver price India", "COPPER": "copper price", "ZINC": "zinc price", "ZINCMINI": "zinc price",
    "LEAD": "lead metal price", "LEADMINI": "lead metal price", "ALUMINIUM": "aluminium price", "ALUMINI": "aluminium price",
    "NICKEL": "nickel price", "MCXBULLDEX": "MCX bullion", "MCXMETLDEX": "base metals MCX",
}

TAGS = [
    ("results", r"\b(q[1-4]\b|quarter|results?|earnings|net profit|profit (rises|falls|jumps|drops)|revenue|ebitda|guidance|margins?)\b"),
    ("analyst", r"\b(target price|price target|upgrade[sd]?|downgrade[sd]?|rating|buy call|sell call|overweight|underweight|"
                r"brokerage|motilal|jefferies|morgan stanley|goldman|nomura|clsa|kotak institutional)\b"),
    ("deal", r"\b(acquisition|acquires?|merger|merge|stake|deal|joint venture|jv|takeover|open offer|order win|bags? order|contract)\b"),
    ("corporate", r"\b(dividend|bonus|split|buyback|rights issue|record date|board meeting|block deal|bulk deal|promoter|pledge|"
                  r"qip|fund ?rais|ipo|ofs)\b"),
    ("regulatory", r"\b(sebi|rbi|cci|ed\b|enforcement directorate|cbi|penalty|probe|show cause|notice|tax demand|gst|court|"
                   r"tribunal|nclt|ban|licen[cs]e)\b"),
    ("management", r"\b(ceo|cfo|md\b|managing director|chairman|resigns?|appoint(s|ed|ment)|steps down|board)\b"),
    ("halt", r"\b(upper circuit|lower circuit|circuit|suspend(ed|s)?|trading halt|halted|f&o ban)\b"),
    ("macro", r"\b(rbi policy|repo rate|inflation|cpi|wpi|gdp|fed\b|federal reserve|opec|rupee|dollar|tariff|budget|fii|dii|"
              r"crude|monsoon)\b"),
]
TAGS = [(n, re.compile(rx, re.I)) for n, rx in TAGS]
STOPWORDS = re.compile(r"\b(LTD\.?|LIMITED|INDUSTRIES|INDIA|CORPORATION|CORP|COMPANY|CO\.?|THE)\b", re.I)


INDEX_QUERY = {"NIFTY": '"Nifty 50" OR Sensex market', "BANKNIFTY": '"Bank Nifty" OR "Nifty Bank"',
               "FINNIFTY": '"Nifty Financial Services" OR "Fin Nifty"', "MIDCPNIFTY": '"Nifty Midcap" market',
               "NIFTYNXT50": '"Nifty Next 50"'}


def query_for(inst):
    if inst.get("kind") == "index":
        return INDEX_QUERY.get(inst["symbol"], '"%s"' % inst["name"])
    if inst["segment"] == "MCX":
        return COMMODITY_QUERY.get(inst["symbol"], inst["name"])
    name = (inst.get("short") or "").strip() or inst["name"]
    if len(name) < 4:
        name = inst["name"]
    return '"%s"' % name.strip().title() if " " in name.strip() else "%s share" % name.strip().title()


def tag(title):
    return [n for n, rx in TAGS if rx.search(title)] or ["general"]


def parse_rss(text, since=None):
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise m.TraderError("the news feed did not parse: %s" % e)
    items = []
    for it in root.iter("item"):
        title = html.unescape((it.findtext("title") or "").strip())
        link = (it.findtext("link") or "").strip()
        src_el = it.find("source")
        source = (src_el.text or "").strip() if src_el is not None else ""
        if source and title.endswith(" - " + source):
            title = title[: -len(" - " + source)]
        pub = it.findtext("pubDate")
        try:
            when = email.utils.parsedate_to_datetime(pub).astimezone(m.IST) if pub else None
        except (TypeError, ValueError):
            when = None
        if since and when and when < since:
            continue
        guid = it.findtext("guid") or link or title
        items.append({"title": title, "link": link, "source": source, "when": when,
                      "id": hashlib.sha1(guid.encode("utf-8")).hexdigest()[:16], "tags": tag(title)})
    items.sort(key=lambda x: x["when"] or dt.datetime.min.replace(tzinfo=m.IST), reverse=True)
    return items


def fetch(inst, hours):
    q = query_for(inst) + " when:%dh" % max(1, int(hours)) if hours < 48 else query_for(inst) + " when:%dd" % max(1, int(hours // 24))
    return parse_rss(m.http_get(GNEWS % urllib.parse.quote(q), accept="application/rss+xml"))


def move(inst, now):
    """(last, previous close, %) from Upstox daily + today's 1-minute bars."""
    days = m.daily_bars(inst, 10, now.date())
    prev = [b for b in days if b[0].date() < now.date()]
    if not prev:
        return None
    pc = prev[-1][4]
    try:
        intra = m.closed_bars(m.upstox_intraday(inst["key"], 1), now, 1)
        last = intra[-1][4] if intra else None
    except m.TraderError:
        last = None
    if last is None:
        today = [b for b in days if b[0].date() == now.date()]
        last = today[-1][4] if today else pc
    return last, pc, m.pct(last, pc)


def main(argv=None):
    m.stdout_utf8()
    p = argparse.ArgumentParser(description="News Monitor: NSE stocks and MCX commodities.")
    p.add_argument("--tickers", help="comma-separated, e.g. RELIANCE,TCS,MCX:CRUDEOIL")
    p.add_argument("--watchlist", action="store_true")
    p.add_argument("--hours", type=float, default=12)
    p.add_argument("--all", action="store_true", help="show items already seen too")
    p.add_argument("--no-move", action="store_true")
    p.add_argument("--max", type=int, default=8, help="headlines per name")
    p.add_argument("--offline", help="a saved RSS file, for one ticker")
    p.add_argument("--now")
    p.add_argument("--config")
    a = p.parse_args(argv)
    cfg = m.load_config(a.config)
    now = m.now_ist(a.now)
    names = []
    if a.tickers:
        names = [t.strip() for t in a.tickers.split(",") if t.strip()]
    if a.watchlist:
        wl = m.read_json(m.path("watchlist.json"), None) or {}
        names += [("MCX:" if h.get("segment") == "MCX" else "") + h["symbol"] for h in wl.get("hits", [])][:20]
    # An option's news is its stock's or its index's news
    names = [m.parse_option(n.split(":", 1)[-1].upper())["u"] if m.parse_option(n.split(":", 1)[-1].upper()) else n for n in names]
    names = list(dict.fromkeys(names))
    if not names:
        raise m.TraderError("name the stocks or commodities: --tickers RELIANCE,MCX:CRUDEOIL (or --watchlist)")
    state_p = m.path("state", "news.json")
    state = m.read_json(state_p, None) or {"seen": {}}
    seen = state["seen"]
    since = now - dt.timedelta(hours=a.hours)
    total_new = 0
    for n in names:
        try:
            inst = m.resolve(n, now.date(), cfg)
        except m.TraderError as e:
            print("%s: %s" % (n, e))
            continue
        head = "== %s" % m.describe(inst)
        if not a.no_move and not a.offline:
            try:
                mv = move(inst, now)
                if mv:
                    head += "   %s vs previous close %s (%+.2f%%)" % (m.px(mv[0], inst["tick"]), m.px(mv[1], inst["tick"]), mv[2])
            except m.TraderError as e:
                head += "   (move unavailable: %s)" % e
        print(head)
        try:
            if a.offline:
                with open(a.offline, encoding="utf-8") as fh:
                    items = parse_rss(fh.read(), since)
            else:
                items = [x for x in fetch(inst, a.hours) if not x["when"] or x["when"] >= since]
        except (m.TraderError, OSError) as e:
            print("   headlines unavailable: %s" % e)
            continue
        fresh = [x for x in items if a.all or x["id"] not in seen]
        if not fresh:
            print("   nothing new in the last %g hours (query: %s)" % (a.hours, query_for(inst)))
            continue
        for x in fresh[: a.max]:
            print("   %s  [%s] %s%s" % (x["when"].strftime("%d %b ") + m.say(x["when"]) if x["when"] else "   ?   ",
                                       ",".join(x["tags"]), x["title"], " (%s)" % x["source"] if x["source"] else ""))
            seen[x["id"]] = now.strftime("%Y-%m-%d %H:%M")
            total_new += 1
        if len(fresh) > a.max:
            print("   ... %d more (raise --max)" % (len(fresh) - a.max))
            for x in fresh[a.max:]:
                seen[x["id"]] = now.strftime("%Y-%m-%d %H:%M")
    cutoff = (now - dt.timedelta(days=7)).strftime("%Y-%m-%d")
    state["seen"] = {k: v for k, v in seen.items() if v >= cutoff}
    m.write_json(state_p, state)
    print("Times: %s. Headlines are leads, not facts: open the source before acting on one." % m.zone_words())
    return 0 if total_new else 1


if __name__ == "__main__":
    m.run(main)
