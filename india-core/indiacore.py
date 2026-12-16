"""Shared core for the India Trader skill pack (NSE stocks, NSE options and
MCX commodities).

Standard-library Python 3.8+ (3.9+ to show times in your own time zone).
Every tool in the pack imports this module from the sibling `india-core/`
folder (or from an `india-core/` folder inside its own, in the claude.ai
bundles). It holds what all of them agree on:

  * the clock: India Standard Time (UTC+5:30, no daylight saving), worked out
    here, never from the computer's time zone; times can also be SHOWN in
    your own zone ("display_tz" in the config, e.g. "Africa/Nairobi")
  * the US open of each commodity in India time, which moves with US
    daylight saving time
  * NSE options: the contracts (Upstox's instrument file), their Zerodha
    trading symbols, and Black-Scholes prices, implied volatility and Greeks
  * the calendars: NSE trading holidays and MCX sessions (MCX closes at 23:30
    while the US is on daylight saving time and at 23:55 otherwise, and on an
    NSE-only holiday MCX opens for the evening session only, at 17:00)
  * instruments: NSE stocks and MCX futures, from Upstox's public instrument
    files (assets.upstox.com, no login), cached for a day
  * bars: Upstox's public candle API (no login) for NSE and MCX, Yahoo
    Finance's chart API as the fallback for NSE stocks
  * charges: Zerodha's published rates for equity intraday and commodity
    futures, overridable in the config
  * the working folder `trader-india/`, the config, JSON files, rounding to
    the tick, rupee formatting and order fingerprints

Facts and where they come from (checked 2026-12-16):
  - NSE normal market 9:15 to 15:30 IST; 75 five-minute bars a day (observed
    in Upstox candles).
  - MCX non-agri 9:00 to 23:30 during US daylight saving time and 9:00 to
    23:55 outside it; on 20 Oct 2026 (Dussehra) and 10 Nov 2026
    (Balipratipada), NSE holidays, MCX traded 17:00 onwards only (observed in
    Upstox candles).
  - 2026 holidays: Zerodha's holiday calendar
    (zerodha.com/marketintel/holiday-calendar), a mirror of the exchanges'
    circulars, read 2026-12-16. The 2027 lists were not published yet: add
    them under "holidays" in trader-india/config.json when they are.
  - Charges: zerodha.com/charges, read 2026-12-16. Options: Rs 20 an order,
    STT 0.15% of the sell premium (from 1 April 2026), NSE transaction
    charge 0.03553% of the premium, stamp 0.003% of the buy premium.
  - NSE options: lot sizes, strikes and expiry days come from Upstox's
    instrument file, never hard-coded (on 2026-12-16 RELIANCE's lot was 500,
    NIFTY's 65 with weekly Tuesday expiries, and the January 2027 monthly
    expiry was Monday the 25th because the 26th is Republic Day).
  - US opens (the old trading-floor opens, when volume usually jumps): NYMEX
    crude oil and natural gas 09:00 New York time, COMEX gold 08:20, silver
    08:25, copper 08:10; base metals have no US open, so the US stock market
    open (09:30) stands in. New York is UTC-4 in US summer, UTC-5 otherwise.
"""

import datetime as _dt
import gzip
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP

VERSION = "1.1.0"
UA = "india-trader-skill/1.1 (+https://github.com/Mannat-Makwana/india-trader-skill)"
IST = _dt.timezone(_dt.timedelta(hours=5, minutes=30), "IST")

UPSTOX_INSTRUMENTS = "https://assets.upstox.com/market-quote/instruments/exchange/%s.json.gz"
UPSTOX_API = "https://api.upstox.com"
YAHOO_HOSTS = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")


class TraderError(Exception):
    """A plain one-line reason the tool cannot go on."""


# --------------------------------------------------------------------------
# The clock

_PINNED = {"day": None}


def now_ist(override=None):
    """Now in IST, or the pinned clock --now "YYYY-MM-DD HH:MM" (IST). A pinned
    clock's date is remembered: pasted bars without a date take it."""
    if override:
        t = parse_ist(override)
        _PINNED["day"] = t.date()
        return t
    return _dt.datetime.now(IST)


def pinned_day():
    return _PINNED["day"] or now_ist().date()


def parse_ist(text):
    """"2026-12-16 10:15" (India time) or an ISO time with an offset, as
    Upstox writes it ("2026-12-16T10:15:00+05:30") -> an IST datetime."""
    t = str(text).strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    try:
        d = _dt.datetime.fromisoformat(t)
    except ValueError:
        raise TraderError('cannot read the time "%s": use "YYYY-MM-DD HH:MM" in India time' % text)
    if d.tzinfo is None:
        d = d.replace(tzinfo=IST)
    return d.astimezone(IST)


def hm(text):
    """"09:15" -> (9, 15)."""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(text or ""))
    if not m:
        raise TraderError('cannot read the time of day "%s": use HH:MM, 24-hour, India time' % text)
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        raise TraderError('"%s" is not a time of day' % text)
    return h, mi


def at(day, hhmm):
    """A date plus "HH:MM" -> an IST datetime."""
    h, mi = hm(hhmm) if isinstance(hhmm, str) else hhmm
    return _dt.datetime(day.year, day.month, day.day, h, mi, tzinfo=IST)


def clock(d):
    """An IST datetime -> "10:15"."""
    return d.astimezone(IST).strftime("%H:%M")


def clock12(d):
    """An IST datetime -> "10:15 AM"."""
    s = d.astimezone(IST).strftime("%I:%M %p")
    return s[1:] if s.startswith("0") else s


def add_minutes(hhmm, minutes):
    h, mi = hm(hhmm)
    t = h * 60 + mi + minutes
    t = max(0, min(t, 23 * 60 + 59))
    return "%02d:%02d" % (t // 60, t % 60)


def _nth_sunday(year, month, n):
    d = _dt.date(year, month, 1)
    d += _dt.timedelta(days=(6 - d.weekday()) % 7)
    return d + _dt.timedelta(weeks=n - 1)


def us_dst(day):
    """True when US daylight saving time is in force on that calendar day
    (second Sunday of March to the first Sunday of November). MCX moves its
    close with it: 23:30 in US summer, 23:55 in US winter."""
    return _nth_sunday(day.year, 3, 2) <= day < _nth_sunday(day.year, 11, 1)


# --------------------------------------------------------------------------
# Showing times in your own zone. Every rule and every flag stays in India
# time; only what the tools PRINT changes.

_DISPLAY = {"zone": None, "name": None}


def display_zone(name):
    """"Africa/Nairobi" (Python 3.9+), "UTC+3" or "+03:00" -> a tzinfo, or None
    for India time."""
    n = str(name or "").strip()
    if not n or n.upper() in ("IST", "ASIA/KOLKATA", "ASIA/CALCUTTA", "INDIA"):
        return None
    mo = re.match(r"^(?:UTC|GMT)?\s*([+-])(\d{1,2})(?::?(\d{2}))?$", n, re.I)
    if mo:
        mins = int(mo.group(2)) * 60 + int(mo.group(3) or 0)
        off = _dt.timedelta(minutes=mins if mo.group(1) == "+" else -mins)
        return _dt.timezone(off, "UTC%s%02d:%02d" % (mo.group(1), mins // 60, mins % 60))
    try:
        from zoneinfo import ZoneInfo  # Python 3.9+
        return ZoneInfo(n)
    except ImportError:
        raise TraderError('showing times in "%s" needs Python 3.9 or later; use an offset like "+03:00"' % n)
    except Exception:
        raise TraderError('"%s" is not a time zone (use a name like "Africa/Nairobi" or an offset like "+03:00")' % n)


def set_display(name):
    """Show times in this zone from now on (config "display_tz", or the
    TRADER_INDIA_TZ environment variable, which wins)."""
    name = os.environ.get("TRADER_INDIA_TZ") or name
    _DISPLAY["zone"] = display_zone(name)
    _DISPLAY["name"] = name if _DISPLAY["zone"] else None


def _zone_label(d):
    lab = d.tzname() or ""
    if not lab or lab[0] in "+-" or lab.startswith("UTC"):
        off = d.utcoffset() or _dt.timedelta(0)
        mins = int(off.total_seconds() // 60)
        lab = "UTC%s%d%s" % ("+" if mins >= 0 else "-", abs(mins) // 60, (":%02d" % (abs(mins) % 60)) if mins % 60 else "")
    return lab


def say(d):
    """An IST datetime -> "18:20 IST", or "15:50 EAT/18:20 IST" when a
    display zone is set (a slash, so it reads inside brackets too). Use it
    for every time a tool prints."""
    d = d.astimezone(IST)
    z = _DISPLAY["zone"]
    if z is None:
        return "%s IST" % d.strftime("%H:%M")
    loc = d.astimezone(z)
    day_note = ""
    if loc.date() != d.date():  # the other side of midnight: name the local day, e.g. "23:51 EAT Wed 16 Dec"
        day_note = " %s" % loc.strftime("%a %d %b")
    return "%s %s%s/%s IST" % (loc.strftime("%H:%M"), _zone_label(loc), day_note, d.strftime("%H:%M"))


def say_hm(day, hhmm):
    """A date plus "HH:MM" (India time) -> say()."""
    return say(at(day, hhmm))


def zone_words():
    """"India time" or "Africa/Nairobi (EAT), with India time after the slash"."""
    z = _DISPLAY["zone"]
    if z is None:
        return "India time (IST)"
    lab = _zone_label(now_ist().astimezone(z))
    return "%s (%s), with India time (IST) after the slash" % (_DISPLAY["name"], lab)


# --------------------------------------------------------------------------
# The US open of each MCX commodity, in India time. Many commodity traders
# start their opening range there, not at the MCX open.

US_OPEN_NY = {
    "CRUDEOIL": ("09:00", "NYMEX crude oil"), "CRUDEOILM": ("09:00", "NYMEX crude oil"),
    "NATURALGAS": ("09:00", "NYMEX natural gas"), "NATGASMINI": ("09:00", "NYMEX natural gas"),
    "GOLD": ("08:20", "COMEX gold"), "GOLDM": ("08:20", "COMEX gold"), "GOLDGUINEA": ("08:20", "COMEX gold"),
    "GOLDPETAL": ("08:20", "COMEX gold"), "GOLDTEN": ("08:20", "COMEX gold"), "MCXBULLDEX": ("08:20", "COMEX gold"),
    "SILVER": ("08:25", "COMEX silver"), "SILVERM": ("08:25", "COMEX silver"), "SILVERMIC": ("08:25", "COMEX silver"),
    "SILVER100": ("08:25", "COMEX silver"), "COPPER": ("08:10", "COMEX copper"),
}
US_STOCKS_OPEN_NY = "09:30"


def us_open(symbol, day):
    """-> ("HH:MM" India time, what it is). New York is UTC-4 while the US is
    on daylight saving time and UTC-5 otherwise, so the India time moves by
    an hour twice a year (crude: 18:30 IST in US summer, 19:30 in US winter)."""
    ny, what = US_OPEN_NY.get(symbol, (US_STOCKS_OPEN_NY, "the US stock market (%s has no US futures open)" % symbol))
    h, mi = hm(ny)
    shift = 9 * 60 + 30 if us_dst(day) else 10 * 60 + 30  # IST minus New York time
    t = h * 60 + mi + shift
    return "%02d:%02d" % (t // 60, t % 60), "%s opens %s New York time (%s)" % (
        what, ny, "US daylight saving time" if us_dst(day) else "US standard time")


# --------------------------------------------------------------------------
# The calendars

# NSE (and BSE) trading holidays on weekdays, 2026. Zerodha's holiday
# calendar, read 2026-12-16. Weekend holidays are left out: weekends are
# closed anyway.
NSE_HOLIDAYS = {
    "2026-01-15": "Municipal Corporation elections in Maharashtra",
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Eid",
    "2026-06-26": "Moharram",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-10": "Diwali-Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2026-12-25": "Christmas",
}
# MCX closed for both sessions (Zerodha's MCX table, weekdays only).
MCX_CLOSED = {
    "2026-01-26": "Republic Day",
    "2026-04-03": "Good Friday",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-12-25": "Christmas",
}
# Every other NSE holiday: MCX closes its morning session and trades from
# 17:00 (observed on 2026-10-20 and 2026-11-10). That is the usual MCX
# pattern, so the tools assume it for each NSE-only holiday and say so.
HOLIDAY_YEARS = {2026}

NSE_OPEN, NSE_CLOSE = "09:15", "15:30"
MCX_OPEN, MCX_EVENING_OPEN = "09:00", "17:00"


def _cfg_dates(cfg, key):
    h = (cfg or {}).get("holidays") or {}
    v = h.get(key) or []
    if isinstance(v, dict):
        return {str(k): str(n) for k, n in v.items()}
    return {str(k): "holiday (your config)" for k in v}


def session(segment, day, cfg=None):
    """The trading session of one segment on one day.

    -> {"segment", "date", "kind": "normal"|"evening"|"closed", "open", "close",
        "why", "note"}; open/close are "HH:MM" India time or None.
    """
    key = day.isoformat()
    note = None
    if day.year not in HOLIDAY_YEARS and not (cfg or {}).get("holidays"):
        note = ("no holiday list for %d is loaded: weekends are known, exchange holidays are not. "
                "Add them under \"holidays\" in trader-india/config.json" % day.year)
    nse_h = dict(NSE_HOLIDAYS)
    nse_h.update(_cfg_dates(cfg, "nse"))
    mcx_closed = dict(MCX_CLOSED)
    mcx_closed.update(_cfg_dates(cfg, "mcx_closed"))
    mcx_evening = _cfg_dates(cfg, "mcx_evening_only")
    base = {"segment": segment, "date": key, "note": note}
    if day.weekday() >= 5:
        return dict(base, kind="closed", open=None, close=None, why=day.strftime("%A"))
    if segment in ("NSE", "NFO"):  # NSE options keep the stock market's hours and holidays
        if key in nse_h:
            return dict(base, kind="closed", open=None, close=None, why="NSE holiday: " + nse_h[key])
        return dict(base, kind="normal", open=NSE_OPEN, close=NSE_CLOSE, why="normal market")
    if segment in ("MCX", "MCXO"):  # MCX options keep the futures' hours
        close = "23:30" if us_dst(day) else "23:55"
        if key in mcx_closed:
            return dict(base, kind="closed", open=None, close=None, why="MCX holiday: " + mcx_closed[key])
        if key in mcx_evening or key in nse_h:
            name = mcx_evening.get(key) or nse_h.get(key)
            return dict(base, kind="evening", open=MCX_EVENING_OPEN, close=close,
                        why="evening session only (%s): MCX closes the morning session on NSE holidays" % name)
        return dict(base, kind="normal", open=MCX_OPEN, close=close,
                    why="MCX closes %s while the US is %s daylight saving time" % (close, "on" if us_dst(day) else "off"))
    raise TraderError("unknown segment %s" % segment)


def session_bounds(segment, day, cfg=None):
    s = session(segment, day, cfg)
    if s["kind"] == "closed":
        return s, None, None
    return s, at(day, s["open"]), at(day, s["close"])


def previous_session_day(segment, day, cfg=None, max_back=15):
    d = day
    for _ in range(max_back):
        d -= _dt.timedelta(days=1)
        if session(segment, d, cfg)["kind"] != "closed":
            return d
    return None


# --------------------------------------------------------------------------
# The working folder and the config

def workdir():
    return os.environ.get("TRADER_INDIA_DIR") or os.path.join(os.getcwd(), "trader-india")


def path(*parts):
    return os.path.join(workdir(), *parts)


DEFAULT_CONFIG = {
    "capital_inr": 100000,
    "cash_buffer_pct": 10,
    "max_position_pct": 75,
    "max_order_inr": 80000,
    "min_order_inr": 500,
    "max_loss_per_trade_inr": 500,
    "max_daily_loss_inr": 1500,
    "max_trades_per_day": 3,
    "more_trades_only_after_profit": False,
    "risk_share_of_profit_pct": 50,
    "max_orders_per_day": 10,
    "min_reward_risk": 1.0,
    "require_stop": True,
    "include_charges": True,
    "nse": {"or_minutes": 15, "no_entries_before": "09:30", "no_entries_after": "14:45", "flat_by": "15:10"},
    "mcx": {"or_minutes": 15, "no_entries_before_minutes_after_open": 15,
            "no_entries_after_minutes_before_close": 60, "flat_by_minutes_before_close": 30,
            "rollover_days": 3, "margin_pct_estimate": 15},
    "product": "MIS",
    "broker": "kite",
    "paper": True,
    "blocked": [],
    "allow_short": False,
    "allow_options": False,
    "allow_margin": False,
    "stop_order": "SL",
    "stop_limit_buffer_pct": 0.5,
    "display_tz": "",
    "notify": True,
    "options": {
        "expiry": "near", "min_days_to_expiry": 2, "strike": "atm",
        "no_expiry_day_entries": True, "min_premium_inr": 2.0, "min_oi_lots": 50,
        "order_type": "LIMIT", "limit_buffer_pct": 1.0, "stop_limit_buffer_pct": 5.0,
        "risk_free_pct": 6.0,
    },
    "charges": {
        "brokerage_pct": 0.03, "brokerage_cap_inr": 20,
        "nse_stt_sell_pct": 0.025, "nse_txn_pct": 0.00307, "nse_stamp_buy_pct": 0.003,
        "mcx_ctt_sell_pct": 0.01, "mcx_txn_pct": 0.0021, "mcx_stamp_buy_pct": 0.002,
        "nfo_brokerage_per_order_inr": 20, "nfo_stt_sell_pct": 0.15, "nfo_txn_pct": 0.03553,
        "nfo_stamp_buy_pct": 0.003,
        "mcxo_brokerage_per_order_inr": 20, "mcxo_ctt_sell_pct": 0.05, "mcxo_txn_pct": 0.0418,
        "mcxo_stamp_buy_pct": 0.003,
        "sebi_per_crore_inr": 10, "gst_pct": 18,
    },
    "holidays": {},
}


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(file=None):
    p = file or path("config.json")
    user = read_json(p, None)
    if user is None:
        cfg = _merge(DEFAULT_CONFIG, {})
        cfg["_source"] = "defaults (no %s yet)" % shown(p)
    else:
        if not isinstance(user, dict):
            raise TraderError("%s is not a JSON object" % p)
        cfg = _merge(DEFAULT_CONFIG, user)
        cfg["_source"] = shown(p)
    set_display(cfg.get("display_tz"))
    return cfg


def shown(p):
    """A path as the user would type it: relative when under the current folder."""
    try:
        r = os.path.relpath(p)
        return p if r.startswith("..") else r
    except ValueError:
        return p


def seg_rules(cfg, segment, day):
    """Entry window and flat-by time for a segment on a day, as "HH:MM"
    strings, plus the session. MCX rules count from its open and close,
    which move with the evening-only days and US daylight saving time."""
    s = session(segment, day, cfg)
    if s["kind"] == "closed":
        return s, None
    if segment in ("NSE", "NFO"):
        r = cfg.get("nse") or {}
        return s, {"or_minutes": int(r.get("or_minutes", 15)),
                   "no_entries_before": r.get("no_entries_before", "09:30"),
                   "no_entries_after": r.get("no_entries_after", "14:45"),
                   "flat_by": r.get("flat_by", "15:10")}
    r = cfg.get("mcx") or {}
    return s, {"or_minutes": int(r.get("or_minutes", 15)),
               "no_entries_before": add_minutes(s["open"], int(r.get("no_entries_before_minutes_after_open", 15))),
               "no_entries_after": add_minutes(s["close"], -int(r.get("no_entries_after_minutes_before_close", 60))),
               "flat_by": add_minutes(s["close"], -int(r.get("flat_by_minutes_before_close", 30)))}


# --------------------------------------------------------------------------
# JSON files

def read_json(p, default=None):
    try:
        if str(p).endswith(".gz"):
            with gzip.open(p, "rt", encoding="utf-8") as fh:
                return json.load(fh)
        with open(p, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        raise TraderError("cannot read %s: %s" % (p, e))


def write_json(p, doc):
    d = os.path.dirname(p)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False, default=_json_default)
        fh.write("\n")
    os.replace(tmp, p)


def _json_default(o):
    if isinstance(o, (_dt.datetime, _dt.date)):
        return o.isoformat()
    if isinstance(o, Decimal):
        return float(o)
    raise TypeError(repr(o))


def fingerprint(obj):
    """A short, stable hash of an order (sorted keys, compact)."""
    s = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=_json_default)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def order_fingerprint(order):
    """The fingerprint of what would reach the broker: the entry, its stop
    order, the symbol, side and quantity. The notes (why, plan) are left out.
    trader-risk records it with each verdict; india-broker matches on it, so
    an edited order is not ready until it passes the check again."""
    return fingerprint({k: order.get(k) for k in ("symbol", "segment", "side", "qty", "kite", "kite_stop")})


# --------------------------------------------------------------------------
# Numbers

def D(x):
    return Decimal(str(x))


def to_tick(price, tick, mode="half"):
    """Round a price to the instrument's tick. mode: down, up, half."""
    t = D(tick)
    q = D(price) / t
    rnd = {"down": ROUND_DOWN, "up": ROUND_UP, "half": ROUND_HALF_UP}[mode]
    return float(q.quantize(Decimal(1), rounding=rnd) * t)


def decimals_for(tick):
    t = D(tick).normalize()
    return max(2, -t.as_tuple().exponent) if t.as_tuple().exponent < 0 else 2


def px(x, tick=0.01):
    """A price with the tick's decimals and Indian grouping, no symbol."""
    return group_in(("%." + str(decimals_for(tick)) + "f") % float(x))


def group_in(s):
    """"1234567.50" -> "12,34,567.50" (Indian grouping)."""
    neg = s.startswith("-")
    s = s.lstrip("-")
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return ("-" if neg else "") + whole + ("." + frac if frac else "")


def inr(x, decimals=2):
    """Rupees with Indian grouping: 123456.5 -> "₹1,23,456.50"."""
    v = float(x)
    s = group_in(("%." + str(decimals) + "f") % abs(v))
    return ("-" if v < 0 else "") + "₹" + s


def pct(a, b):
    return (float(a) / float(b) - 1.0) * 100.0 if b else 0.0


# --------------------------------------------------------------------------
# HTTP

def http_get(url, accept="application/json", tries=3, timeout=30, binary=False):
    """GET with this pack's user agent. One wait-and-retry on 429 or 5xx.
    Upstox refuses Python's default user agent, so one is always sent."""
    if os.environ.get("TRADER_INDIA_NO_NET"):
        raise TraderError("network is switched off (TRADER_INDIA_NO_NET): %s" % url.split("?")[0])
    last = None
    for i in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                return data if binary else data.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            last = "HTTP %d" % e.code
            if e.code in (429, 500, 502, 503, 504) and i + 1 < tries:
                time.sleep(5 if e.code == 429 else 2)
                continue
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            raise TraderError("%s from %s %s" % (last, url.split("?")[0], _short_err(body)))
        except (urllib.error.URLError, OSError) as e:
            last = str(getattr(e, "reason", e))
            if i + 1 < tries:
                time.sleep(2)
                continue
    raise TraderError("could not reach %s (%s)" % (url.split("?")[0], last))


def _short_err(body):
    try:
        doc = json.loads(body)
        errs = doc.get("errors") or []
        if errs:
            return "(%s)" % errs[0].get("message")
    except ValueError:
        pass
    return ""


# --------------------------------------------------------------------------
# Instruments

# Non-agri MCX futures the pack trades intraday. Agri contracts keep
# different hours and are not supported.
COMMODITIES = {
    "GOLD": "Gold (1 kg)", "GOLDM": "Gold Mini (100 g)", "GOLDGUINEA": "Gold Guinea (8 g)",
    "GOLDPETAL": "Gold Petal (1 g)", "GOLDTEN": "Gold Ten (10 g)",
    "SILVER": "Silver (30 kg)", "SILVERM": "Silver Mini (5 kg)", "SILVERMIC": "Silver Micro (1 kg)",
    "SILVER100": "Silver 100 g",
    "CRUDEOIL": "Crude Oil (100 bbl)", "CRUDEOILM": "Crude Oil Mini (10 bbl)",
    "NATURALGAS": "Natural Gas (1,250 mmBtu)", "NATGASMINI": "Natural Gas Mini (250 mmBtu)",
    "COPPER": "Copper (2,500 kg)", "ZINC": "Zinc (5 MT)", "ZINCMINI": "Zinc Mini (1 MT)",
    "LEAD": "Lead (5 MT)", "LEADMINI": "Lead Mini (1 MT)", "ALUMINIUM": "Aluminium (5 MT)",
    "ALUMINI": "Aluminium Mini (1 MT)", "NICKEL": "Nickel (250 kg)",
    "MCXBULLDEX": "MCX Bulldex (index future)", "MCXMETLDEX": "MCX Metldex (index future)",
}
AGRI = {"CARDAMOM", "COTTON", "COTTONOIL", "KAPAS", "MENTHAOIL", "SUNOIL", "CASTORSEED", "STEELREBAR", "ELECDMBL"}
# Aliases people type.
ALIASES = {"CRUDE": "CRUDEOIL", "CRUDEMINI": "CRUDEOILM", "NATGAS": "NATURALGAS", "NG": "NATURALGAS",
           "GOLDMINI": "GOLDM", "SILVERMINI": "SILVERM", "SILVERMICRO": "SILVERMIC"}

SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9&\-]{0,19}$")
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def cache_dir():
    return path("cache")


def _download_instruments(exchange):
    raw = http_get(UPSTOX_INSTRUMENTS % exchange, accept="*/*", binary=True, timeout=120)
    try:
        return json.loads(gzip.decompress(raw).decode("utf-8"))
    except (OSError, ValueError) as e:
        raise TraderError("Upstox's %s instrument file did not decode: %s" % (exchange, e))


def compact_nse(rows):
    out = {}
    for x in rows:
        if x.get("segment") == "NSE_EQ" and x.get("instrument_type") == "EQ":
            sym = x.get("trading_symbol")
            if not sym:
                continue
            out[sym] = {"key": x["instrument_key"], "name": x.get("name") or "",
                        "short": x.get("short_name") or "", "isin": x.get("isin") or "",
                        "tick": (x.get("tick_size") or 5) / 100.0, "type": x.get("security_type") or ""}
    return out


def compact_mcx(rows):
    out = []
    for x in rows:
        if x.get("segment") == "MCX_FO" and x.get("instrument_type") == "FUT":
            out.append({"underlying": x.get("underlying_symbol") or x.get("asset_symbol"),
                        "key": x["instrument_key"], "contract": x.get("trading_symbol"),
                        "expiry_ms": x.get("expiry"), "lot_size": x.get("lot_size"),
                        "point_value": x.get("qty_multiplier"), "tick": (x.get("tick_size") or 100) / 100.0,
                        "unit": x.get("price_quote_unit") or ""})
    return out


def compact_mcxo(rows):
    """MCX options (on the commodity futures), one compact row each. "lot" is
    the rupees one lot moves for ₹1 on the premium (Upstox's qty_multiplier),
    "units" and "unit" what a lot holds (10 BBL, 100 GRMS, 5 KGS)."""
    out = []
    for x in rows:
        if x.get("segment") == "MCX_FO" and x.get("instrument_type") in ("CE", "PE"):
            out.append({"u": x.get("underlying_symbol") or x.get("asset_symbol"), "key": x["instrument_key"],
                        "contract": x.get("trading_symbol"), "expiry_ms": x.get("expiry"),
                        "lot": x.get("qty_multiplier") or x.get("lot_size"), "units": x.get("lot_size"),
                        "unit": x.get("price_quote_unit") or "", "strike": x.get("strike_price"),
                        "type": x["instrument_type"], "tick": (x.get("tick_size") or 100) / 100.0,
                        "weekly": False, "ukey": x.get("underlying_key"), "utype": "FUT"})
    return out


def compact_nfo(rows):
    """NSE options (stock and index), one compact row each."""
    out = []
    for x in rows:
        if x.get("segment") == "NSE_FO" and x.get("instrument_type") in ("CE", "PE"):
            out.append({"u": x.get("underlying_symbol") or x.get("asset_symbol"), "key": x["instrument_key"],
                        "contract": x.get("trading_symbol"), "expiry_ms": x.get("expiry"), "lot": x.get("lot_size"),
                        "strike": x.get("strike_price"), "type": x["instrument_type"],
                        "tick": (x.get("tick_size") or 5) / 100.0, "weekly": bool(x.get("weekly")),
                        "ukey": x.get("underlying_key"), "utype": x.get("underlying_type") or ""})
    return out


_CACHE_NAMES = {"NSE": "nse_eq.json", "MCX": "mcx_fut.json", "NFO": "nse_fo.json", "MCXO": "mcx_opt.json"}
_MEMO = {}


def instruments(exchange, max_age_hours=20):
    """The compact NSE equity map, MCX futures list or NSE options list,
    cached in trader-india/cache/ and refreshed once a day. NSE stocks and
    NSE options come from the same Upstox file, so one download fills both."""
    if exchange in _MEMO:
        return _MEMO[exchange]
    p = os.path.join(cache_dir(), _CACHE_NAMES[exchange])
    doc = read_json(p, None)
    fresh = doc is not None and (time.time() - doc.get("fetched_at", 0)) < max_age_hours * 3600
    if fresh or (doc is not None and os.environ.get("TRADER_INDIA_NO_NET")):
        _MEMO[exchange] = doc["items"]
        return doc["items"]
    src = "MCX" if exchange in ("MCX", "MCXO") else "NSE"
    try:
        rows = _download_instruments(src)
    except TraderError:
        if doc is not None:
            return doc["items"]  # stale beats nothing; the contract dates still say how old
        raise
    made = ({"MCX": compact_mcx(rows), "MCXO": compact_mcxo(rows)} if src == "MCX"
            else {"NSE": compact_nse(rows), "NFO": compact_nfo(rows)})
    for ex, items in made.items():
        write_json(os.path.join(cache_dir(), _CACHE_NAMES[ex]),
                   {"source": UPSTOX_INSTRUMENTS % src, "fetched_at": time.time(), "items": items})
        _MEMO[ex] = items
    return made[exchange]


# NSE indices with options. They are signals only: an index cannot be bought,
# its options can. Yahoo symbols are the fallback for their charts.
INDICES = {"NIFTY": ("Nifty 50", "^NSEI"), "BANKNIFTY": ("Nifty Bank", "^NSEBANK"),
           "FINNIFTY": ("Nifty Financial Services", "NIFTY_FIN_SERVICE.NS"),
           "MIDCPNIFTY": ("Nifty Midcap Select", "NIFTY_MID_SELECT.NS"), "NIFTYNXT50": ("Nifty Next 50", "^NSMIDCP")}
INDEX_ALIASES = {"NIFTY50": "NIFTY", "NIFTY 50": "NIFTY", "BANK NIFTY": "BANKNIFTY", "NIFTYBANK": "BANKNIFTY",
                 "FIN NIFTY": "FINNIFTY", "MIDCAP NIFTY": "MIDCPNIFTY"}
WEEK_CODES = "123456789OND"  # Zerodha's month code in a weekly option symbol

_OPT_SPACED = re.compile(r"^([A-Z0-9&\-]+)\s+(\d+(?:\.\d+)?)\s*(CE|PE)(?:\s+(\d{1,2})\s*([A-Z]{3})(?:\s*(\d{2}|\d{4}))?)?$")
_OPT_MONTHLY = re.compile(r"^([A-Z0-9&\-]+?)(\d{2})(%s)(\d+(?:\.\d+)?)(CE|PE)$" % "|".join(MONTHS))
_OPT_WEEKLY = re.compile(r"^([A-Z0-9&\-]+?)(\d{2})([1-9OND])(\d{2})(\d+(?:\.\d+)?)(CE|PE)$")


def parse_option(text):
    """An option the user typed -> {"u", "strike", "type", "year", "month", "day"}
    (the date parts may be None), or None when it is not an option.
    Accepts "RELIANCE 1280 CE", "RELIANCE 1280 CE 29 DEC", "NFO:RELIANCE26DEC1280CE"
    (Zerodha's monthly symbol) and "NIFTY26D2225700CE" (Zerodha's weekly symbol)."""
    t = re.sub(r"\s+", " ", str(text or "").strip().upper())
    if t.startswith("NFO:") or t.startswith("MCX:"):
        t = t[4:]
    mo = _OPT_SPACED.match(t)
    if mo:
        y = mo.group(6)
        return {"u": mo.group(1), "strike": float(mo.group(2)), "type": mo.group(3),
                "day": int(mo.group(4)) if mo.group(4) else None,
                "month": MONTHS.index(mo.group(5)) + 1 if mo.group(5) in MONTHS else None,
                "year": (int(y) % 100) + 2000 if y else None}
    # monthly first: a 6-digit strike (MCX gold, silver: GOLDM26DEC132000CE)
    # would otherwise also fit the weekly pattern
    mo = _OPT_MONTHLY.match(t.replace(" ", ""))
    if mo:
        return {"u": mo.group(1), "strike": float(mo.group(4)), "type": mo.group(5), "day": None,
                "month": MONTHS.index(mo.group(3)) + 1, "year": 2000 + int(mo.group(2)), "monthly": True}
    mo = _OPT_WEEKLY.match(t.replace(" ", ""))
    if mo:
        return {"u": mo.group(1), "strike": float(mo.group(5)), "type": mo.group(6), "day": int(mo.group(4)),
                "month": WEEK_CODES.index(mo.group(3)) + 1, "year": 2000 + int(mo.group(2))}
    return None


def parse_symbol(text):
    """"NSE:RELIANCE" / "MCX:CRUDEOIL" / "reliance" / "NIFTY" -> (segment, SYMBOL).
    An option in Zerodha's form ("RELIANCE26DEC1280CE") -> ("NFO", that symbol)."""
    t = str(text or "").strip().upper()
    t = INDEX_ALIASES.get(t, t)
    spec = parse_option(t)
    if t.startswith("NFO:") or (spec and " " not in t):
        sym = t.split(":", 1)[-1].replace(" ", "")
        u = ALIASES.get(spec["u"], spec["u"]) if spec else None
        return ("MCXO" if u in COMMODITIES else "NFO"), sym
    seg = None
    if ":" in t:
        seg, t = t.split(":", 1)
        seg = {"NSE": "NSE", "MCX": "MCX", "BSE": "BSE"}.get(seg, seg)
    if t.endswith(".NS"):
        seg, t = "NSE", t[:-3]
    t = ALIASES.get(t, t)
    if not SYMBOL_RE.match(t):
        raise TraderError('"%s" is not an NSE symbol, an NSE option or an MCX commodity' % text)
    if seg is None:
        seg = "MCX" if t in COMMODITIES or t in AGRI else "NSE"
    if seg not in ("NSE", "MCX"):
        raise TraderError("%s: only NSE stocks and options and MCX commodities are supported" % text)
    return seg, t


def kite_mcx_symbol(underlying, expiry):
    """Zerodha's MCX futures trading symbol: CRUDEOIL + 27 + JAN + FUT.
    Always confirm it with Kite's search_instruments before an order."""
    return "%s%02d%sFUT" % (underlying, expiry.year % 100, MONTHS[expiry.month - 1])


def strike_text(k):
    k = float(k)
    return str(int(k)) if k == int(k) else ("%.2f" % k).rstrip("0").rstrip(".")


def kite_option_symbol(underlying, expiry, strike, typ, monthly):
    """Zerodha's NFO option symbol. Monthly (the last expiry of the month):
    RELIANCE + 26 + DEC + 1280 + CE. Weekly: NIFTY + 26 + D (month code
    1-9, O, N, D) + 22 (day) + 25700 + CE. Always confirm it with Kite's
    search_instruments before an order."""
    if monthly:
        return "%s%02d%s%s%s" % (underlying, expiry.year % 100, MONTHS[expiry.month - 1], strike_text(strike), typ)
    return "%s%02d%s%02d%s%s" % (underlying, expiry.year % 100, WEEK_CODES[expiry.month - 1], expiry.day,
                                strike_text(strike), typ)


def _expiry_date(ms):
    return _dt.datetime.fromtimestamp(ms / 1000.0, IST).date()


OPTION_SEGS = ("NFO", "MCXO")


def is_option_seg(segment):
    """NSE options (NFO) and MCX options (MCXO): bought for a premium paid in full."""
    return segment in OPTION_SEGS


def market_of(segment):
    """The market whose hours and holidays a segment keeps."""
    return {"NFO": "NSE", "MCXO": "MCX"}.get(segment, segment)


def kite_lot(segment, lot_size):
    """Kite's quantity per lot: an NSE option counts shares, MCX counts lots."""
    return int(lot_size or 1) if segment == "NFO" else 1


def option_rows(underlying):
    """Every listed option on one underlying (an NSE stock or index, or an
    MCX commodity), with its expiry as a date and whether it is that month's
    last (monthly) expiry. MCX options are all monthly."""
    on_mcx = underlying in COMMODITIES
    rows = [dict(x) for x in instruments("MCXO" if on_mcx else "NFO") if x["u"] == underlying]
    last = {}
    for x in rows:
        x["expiry"] = _expiry_date(x["expiry_ms"])
        k = (x["expiry"].year, x["expiry"].month)
        last[k] = max(last.get(k, x["expiry"]), x["expiry"])
    for x in rows:
        x["monthly"] = on_mcx or x["expiry"] == last[(x["expiry"].year, x["expiry"].month)]
        x["mcx"] = on_mcx
    return rows


def fno_underlyings():
    """{SYMBOL: "stock" | "index"} of everything with NSE options."""
    out = {}
    for x in instruments("NFO"):
        out[x["u"]] = "index" if x.get("utype") == "INDEX" else "stock"
    return out


def expiries(underlying, day):
    return sorted({x["expiry"] for x in option_rows(underlying) if x["expiry"] >= day})


def choose_expiry(underlying, day, cfg=None, which=None):
    """near (default): the first expiry at least options.min_days_to_expiry
    days away; next: the one after it; or a date "YYYY-MM-DD". -> (date, note)"""
    cfg = cfg or DEFAULT_CONFIG
    oc = cfg.get("options") or {}
    which = str(which or oc.get("expiry") or "near").lower()
    ex = expiries(underlying, day)
    if not ex:
        raise TraderError("%s has no live options (%s)" % (
            underlying, "not in Upstox's MCX options list" if underlying in COMMODITIES else "it is not in the F&O list"))
    if re.match(r"^\d{4}-\d{2}-\d{2}$", which):
        d = _dt.date.fromisoformat(which)
        if d not in ex:
            raise TraderError("%s has no %s expiry (live: %s)" % (underlying, which, ", ".join(e.isoformat() for e in ex[:6])))
        return d, None
    gap = int(oc.get("min_days_to_expiry", 2))
    ok = [e for e in ex if (e - day).days >= gap] or ex
    note = None
    if ok[0] != ex[0]:
        note = "the %s expiry is under %d days away: using %s (time decay is fastest in the last days)" % (
            ex[0].isoformat(), gap, ok[0].isoformat())
    if which == "next":
        if len(ok) < 2:
            raise TraderError("%s has no expiry after %s" % (underlying, ok[0].isoformat()))
        return ok[1], None
    if which != "near":
        raise TraderError('--expiry "%s": use near, next or a date YYYY-MM-DD' % which)
    return ok[0], note


def choose_strike(rows, spot, typ, which="atm"):
    """atm: the listed strike nearest the price; itm1/otm1, itm2/otm2, ...:
    that many strikes into or out of the money; or a strike price."""
    strikes = sorted({x["strike"] for x in rows})
    if not strikes:
        raise TraderError("no strikes listed")
    w = str(which or "atm").lower()
    atm = min(strikes, key=lambda k: (abs(k - spot), k))
    i = strikes.index(atm)
    mo = re.match(r"^(itm|otm)(\d+)$", w)
    if w == "atm":
        return atm
    if mo:
        n = int(mo.group(2))
        up = (mo.group(1) == "otm") == (typ == "CE")  # OTM calls and ITM puts sit above the price
        j = i + n if up else i - n
        if j < 0 or j >= len(strikes):
            raise TraderError("no strike %s from the money (strikes listed: %s to %s)" % (w, strike_text(strikes[0]), strike_text(strikes[-1])))
        return strikes[j]
    try:
        k = float(w)
    except ValueError:
        raise TraderError('--strike "%s": use atm, itm1, otm1, ... or a strike price' % which)
    if k not in strikes:
        near = sorted(strikes, key=lambda s: abs(s - k))[:4]
        raise TraderError("no %s strike (nearest listed: %s)" % (strike_text(k), ", ".join(strike_text(x) for x in sorted(near))))
    return k


MCX_UNITS = {"GRMS": "g", "KGS": "kg", "BBL": "bbl", "MMBTU": "mmBtu", "MT": "t"}


def mcx_quote(units, lot, unit):
    """What one lot holds and what the premium is quoted per: gold mini, a lot
    of 100 g moving ₹10 per ₹1, is quoted per 10 g. -> ("100 g", "10 g")"""
    u = MCX_UNITS.get(str(unit).upper(), str(unit).lower() or "unit")
    per = float(units or 0) / float(lot or 1)
    return "%s %s" % (strike_text(units or 0), u), (u if abs(per - 1) < 1e-9 or per <= 0 else "%s %s" % (strike_text(per), u))


def mcx_future_name(key):
    """The MCX futures contract (e.g. "CRUDEOILM FUT 19 JAN 27") an option is written on."""
    try:
        for x in instruments("MCX"):
            if x["key"] == key:
                return x["contract"]
    except TraderError:
        pass
    return None


def option_inst(row, underlying, day=None):
    """A compact option row -> an instrument dict like resolve() returns."""
    e = row["expiry"]
    if row.get("mcx"):
        ks = kite_option_symbol(underlying, e, row["strike"], row["type"], True)
        fut = mcx_future_name(row.get("ukey"))
        exp_t = _dt.datetime.fromtimestamp(row["expiry_ms"] / 1000.0, IST).strftime("%H:%M")
        lot_desc, per = mcx_quote(row.get("units"), row["lot"], row.get("unit"))
        name = "%s %s %s, MCX option expiring %s on %s" % (underlying, strike_text(row["strike"]), row["type"],
                                                           e.strftime("%d %b %Y"), fut or "its future")
        return {"symbol": ks, "segment": "MCXO", "exchange": "MCX", "key": row["key"], "yahoo": None, "name": name,
                "short": name, "isin": None, "tick": row["tick"], "point_value": row["lot"], "lot_size": row["lot"],
                "unit": per, "qty_unit": "lots", "contract": row["contract"], "expiry": e.isoformat(),
                "kite_symbol": ks, "note": None, "underlying": underlying, "underlying_key": row.get("ukey"),
                "underlying_contract": fut, "strike": row["strike"], "option_type": row["type"], "monthly": True,
                "on_future": True, "expiry_time": exp_t, "lot_desc": lot_desc}
    ks = kite_option_symbol(underlying, e, row["strike"], row["type"], row["monthly"])
    name = "%s %s %s, %s expiry %s" % (underlying, strike_text(row["strike"]), row["type"],
                                       "monthly" if row["monthly"] else "weekly", e.strftime("%d %b %Y"))
    return {"symbol": ks, "segment": "NFO", "exchange": "NFO", "key": row["key"], "yahoo": None, "name": name,
            "short": name, "isin": None, "tick": row["tick"], "point_value": row["lot"], "lot_size": row["lot"],
            "unit": "share", "qty_unit": "lots", "contract": row["contract"], "expiry": e.isoformat(),
            "kite_symbol": ks, "note": None, "underlying": underlying, "underlying_key": row.get("ukey"),
            "strike": row["strike"], "option_type": row["type"], "monthly": row["monthly"]}


def resolve_option(spec, day, cfg=None, text=None):
    """{"u", "strike", "type", year/month/day} -> one listed option contract."""
    u = INDEX_ALIASES.get(spec["u"], spec["u"])
    u = ALIASES.get(u, u)
    rows = [x for x in option_rows(u) if x["expiry"] >= day and x["type"] == spec["type"]
            and abs(x["strike"] - spec["strike"]) < 1e-9]
    if not rows:
        if not option_rows(u):
            raise TraderError("%s has no live options (%s)" % (
                u, "not in Upstox's MCX options list" if u in COMMODITIES else "it is not in the F&O list"))
        raise TraderError("no live %s %s %s option" % (u, strike_text(spec["strike"]), spec["type"]))
    if spec.get("year"):
        rows = [x for x in rows if x["expiry"].year == spec["year"] and x["expiry"].month == spec["month"]
                and (spec.get("day") is None or x["expiry"].day == spec["day"])]
        if spec.get("monthly"):
            rows = [x for x in rows if x["monthly"]]
        if not rows:
            raise TraderError("no %s option expiring then: %s" % (u, text or ""))
        row = sorted(rows, key=lambda x: x["expiry"])[-1 if spec.get("monthly") else 0]
    else:
        e, _ = choose_expiry(u, day, cfg)
        row = [x for x in rows if x["expiry"] == e] or sorted(rows, key=lambda x: x["expiry"])
        row = row[0]
    return option_inst(row, u, day)


def resolve(text, day=None, cfg=None, contract=None, next_month=False):
    """A symbol the user typed -> one instrument:
    {symbol, segment ("NSE" | "MCX" | "NFO"), exchange, key, yahoo, name, tick,
     point_value, unit, qty_unit ("shares" | "lots"), contract, expiry,
     kite_symbol, note}; an index adds kind "index" (a signal, not tradable);
    an option adds lot_size, underlying, strike, option_type, monthly."""
    day = day or now_ist().date()
    cfg = cfg or DEFAULT_CONFIG
    spec = parse_option(text)
    if spec:
        return resolve_option(spec, day, cfg, text)
    seg, sym = parse_symbol(text)
    if seg == "NSE" and sym in INDICES:
        try:
            rows = [x for x in instruments("NFO") if x["u"] == sym]
        except TraderError:
            rows = []  # no network: the index's own key still works for pasted or saved bars
        key = rows[0]["ukey"] if rows else "NSE_INDEX|%s" % INDICES[sym][0]
        return {"symbol": sym, "segment": "NSE", "exchange": "NSE", "key": key, "yahoo": INDICES[sym][1],
                "name": INDICES[sym][0] + " (index)", "short": INDICES[sym][0], "isin": None, "tick": 0.05,
                "point_value": 1, "unit": "point", "qty_unit": "points", "contract": None, "expiry": None,
                "kite_symbol": sym, "note": None, "kind": "index"}
    if seg == "NSE":
        try:
            eq = instruments("NSE")
        except TraderError as e:
            # No network and no cached list (claude.ai without allowed domains): a stock can still
            # be planned on pasted prices. The tick is a guess, so say it.
            if not re.match(r"^[A-Z0-9&\-]{1,20}$", sym):
                raise
            return {"symbol": sym, "segment": "NSE", "exchange": "NSE", "key": None, "yahoo": sym + ".NS",
                    "name": sym, "short": "", "isin": None, "tick": 0.05, "point_value": 1, "unit": "share",
                    "qty_unit": "shares", "contract": None, "expiry": None, "kite_symbol": sym, "kind": "stock",
                    "note": "Upstox's instrument list could not be reached (%s): %s is not checked against NSE's list "
                            "and its tick is taken as ₹0.05; check both in Kite" % (e, sym)}
        row = eq.get(sym)
        if not row:
            raise TraderError("%s is not an NSE equity symbol in Upstox's list (check the spelling, e.g. M&M, BAJAJ-AUTO)" % sym)
        return {"symbol": sym, "segment": "NSE", "exchange": "NSE", "key": row["key"], "yahoo": sym + ".NS",
                "name": row.get("name") or sym, "short": row.get("short") or "", "isin": row.get("isin"),
                "tick": row.get("tick") or 0.05, "point_value": 1, "unit": "share", "qty_unit": "shares",
                "contract": None, "expiry": None, "kite_symbol": sym, "note": None, "kind": "stock"}
    if sym in AGRI:
        raise TraderError("%s is an agri contract with its own hours; this pack covers non-agri MCX futures (%s)"
                          % (sym, ", ".join(sorted(list(COMMODITIES))[:8]) + ", ..."))
    if sym not in COMMODITIES:
        raise TraderError("%s is not a supported MCX commodity" % sym)
    futs = [x for x in instruments("MCX") if x["underlying"] == sym]
    for x in futs:
        x["expiry"] = _dt.datetime.fromtimestamp(x["expiry_ms"] / 1000.0, IST).date()
    futs = sorted([x for x in futs if x["expiry"] >= day], key=lambda x: x["expiry"])
    if not futs:
        raise TraderError("no live %s futures contract in Upstox's MCX list" % sym)
    note = None
    if contract:
        pick = [x for x in futs if x["contract"].replace(" ", "").upper() == contract.replace(" ", "").upper()
                or kite_mcx_symbol(sym, x["expiry"]) == contract.upper()]
        if not pick:
            raise TraderError("no live %s contract named %s (live: %s)" % (sym, contract, ", ".join(x["contract"] for x in futs)))
        c = pick[0]
    else:
        roll = int(((cfg.get("mcx") or {}).get("rollover_days", 3)))
        live = [x for x in futs if (x["expiry"] - day).days > roll] or futs
        c = live[1] if next_month and len(live) > 1 else live[0]
        if c is not futs[0]:
            note = "%s expires %s, within %d days: using the next contract, %s" % (
                futs[0]["contract"], futs[0]["expiry"].isoformat(), roll, c["contract"])
    return {"symbol": sym, "segment": "MCX", "exchange": "MCX", "key": c["key"], "yahoo": None,
            "name": COMMODITIES[sym], "short": COMMODITIES[sym], "isin": None, "tick": c["tick"],
            "point_value": c["point_value"], "unit": c["unit"], "qty_unit": "lots",
            "contract": c["contract"], "expiry": c["expiry"].isoformat(),
            "kite_symbol": kite_mcx_symbol(sym, c["expiry"]), "note": note, "kind": "future"}


def instrument_for(symbol, segment, day=None, cfg=None, contract=None):
    """Re-resolve an instrument a tool saved (symbol + segment)."""
    pre = {"MCX": "MCX:", "NFO": "NFO:", "MCXO": "MCX:"}.get(segment, "")
    return resolve(pre + symbol, day, cfg, contract=contract)


def describe(inst):
    if inst["segment"] == "MCXO":
        return "%s (MCX option: %s; a lot is %s, so ₹1 on the premium is %s a lot)" % (
            inst["symbol"], inst["name"], inst.get("lot_desc") or "?", inr(inst["lot_size"], 0))
    if inst["segment"] == "NFO":
        return "%s (NSE option: %s; a lot is %s shares, so ₹1 on the premium is %s a lot)" % (
            inst["symbol"], inst["name"], group_in(str(inst["lot_size"])), inr(inst["lot_size"], 0))
    if inst.get("kind") == "index":
        return "%s (NSE index, %s: a signal only; trade it through its options)" % (inst["symbol"], inst["short"])
    if inst["segment"] == "NSE":
        return "%s (NSE, %s)" % (inst["symbol"], inst["name"])
    return "%s (MCX %s, expires %s; %s a lot moves %s per ₹1)" % (
        inst["symbol"], inst["contract"], inst["expiry"], inst["name"], inr(inst["point_value"], 0))


# --------------------------------------------------------------------------
# Bars: [start (IST datetime), open, high, low, close, volume(, open interest)]
# Option and futures candles from Upstox carry the open interest as a 7th value.

def _bars_from_upstox(doc):
    if not isinstance(doc, dict) or doc.get("status") not in ("success", None) or "data" not in doc:
        errs = (doc or {}).get("errors") if isinstance(doc, dict) else None
        raise TraderError("Upstox: %s" % ((errs or [{}])[0].get("message") or "unexpected answer"))
    out = []
    for c in (doc.get("data") or {}).get("candles") or []:
        if c is None or len(c) < 6 or c[4] is None:
            continue
        b = [parse_ist(c[0]), float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5] or 0)]
        if len(c) > 6 and c[6]:
            b.append(float(c[6]))
        out.append(b)
    out.sort(key=lambda b: b[0])
    return out


def _bars_from_yahoo(doc):
    res = (((doc or {}).get("chart") or {}).get("result") or [None])[0]
    if not res:
        err = ((doc or {}).get("chart") or {}).get("error") or {}
        raise TraderError("Yahoo: %s" % (err.get("description") or "no chart in the answer"))
    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    out = []
    for i, t in enumerate(ts):
        try:
            o, h, l, c, v = q["open"][i], q["high"][i], q["low"][i], q["close"][i], (q.get("volume") or [0] * len(ts))[i]
        except (KeyError, IndexError):
            continue
        if None in (o, h, l, c):
            continue
        out.append([_dt.datetime.fromtimestamp(t, IST), float(o), float(h), float(l), float(c), float(v or 0)])
    out.sort(key=lambda b: b[0])
    return out


def bars_from_doc(doc):
    """Read any of the shapes this pack saves or fetches."""
    if isinstance(doc, dict) and "bars" in doc:
        return [[parse_ist(b[0])] + [float(x) for x in b[1:7]] for b in doc["bars"]]
    if isinstance(doc, dict) and "chart" in doc:
        return _bars_from_yahoo(doc)
    if isinstance(doc, dict) and "data" in doc:
        return _bars_from_upstox(doc)
    if isinstance(doc, list):  # several Upstox answers glued together
        out = []
        for d in doc:
            out.extend(bars_from_doc(d))
        return dedupe_bars(out)
    raise TraderError("not a bar file this pack knows (Upstox candles, Yahoo chart, or {\"bars\": [...]})")


def dedupe_bars(bars):
    seen = {}
    for b in bars:
        seen[b[0]] = b
    return [seen[k] for k in sorted(seen)]


def bars_to_doc(bars, meta=None):
    d = dict(meta or {})
    d["bars"] = [[b[0].isoformat()] + [round(x, 4) for x in b[1:7]] for b in bars]
    return d


_TEXT_BAR = re.compile(r"^\s*(?:(\d{4}-\d{2}-\d{2})[ T])?(\d{1,2}:\d{2})(?::\d{2})?(?:\s*(?:IST|[+]05:?30))?\s*[,;\t ]\s*"
                       r"([0-9.,]+)\s*[,;\t ]\s*([0-9.,]+)\s*[,;\t ]\s*([0-9.,]+)\s*[,;\t ]\s*([0-9.,]+)"
                       r"(?:\s*[,;\t ]\s*([0-9.,]+))?\s*$")


def bars_from_text(text, day=None):
    """Bars typed or pasted as text, one a line, India time:
    "2026-12-16 18:20, 7105, 7112, 7101, 7110, 1520" or "18:20 7105 7112 7101 7110"
    (date, time, open, high, low, close, volume; the date and the volume can
    be left out). Header lines and blank lines are skipped. A pasted price
    with Indian grouping (1,24,617.00) needs tabs or spaces between values."""
    out = []
    for line in str(text).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        sep_is_comma = "\t" not in line and line.count(",") >= 4 and not re.search(r"\d,\d{2},\d{3}", line)
        mo = _TEXT_BAR.match(line if sep_is_comma else line.replace(",", ""))
        if not mo:
            if re.search(r"[A-Za-z]{3,}", line) and not out:
                continue  # a header
            raise TraderError('cannot read the bar line "%s": use "HH:MM open high low close [volume]"' % line.strip())
        d = mo.group(1) or (day.isoformat() if day else None)
        if not d:
            raise TraderError("the bar lines have no date: add it, or give --now")
        vals = [float(x.replace(",", "")) for x in mo.group(3, 4, 5, 6)]
        vol = float(mo.group(7).replace(",", "")) if mo.group(7) else 0.0
        out.append([parse_ist("%s %s" % (d, mo.group(2)))] + vals + [vol])
    if not out:
        raise TraderError("no bar lines in the text")
    return dedupe_bars(out)


def load_offline(p, symbol=None, day=None):
    """A saved bar file (Upstox or Yahoo JSON, {"bars": [...]}, .gz ok, or
    pasted bars in a .csv/.txt file), or a folder holding SYMBOL.json(.gz)."""
    if os.path.isdir(p):
        if not symbol:
            raise TraderError("--offline %s is a folder: name the symbol" % p)
        for name in (symbol + ".json", symbol + ".json.gz", symbol + ".csv", symbol + ".txt"):
            q = os.path.join(p, name)
            if os.path.exists(q):
                return load_offline(q, symbol, day)
        raise TraderError("no %s.json in %s" % (symbol, p))
    if str(p).lower().endswith((".csv", ".txt")):
        try:
            with open(p, encoding="utf-8") as fh:
                return bars_from_text(fh.read(), day)
        except FileNotFoundError:
            raise TraderError("no file %s" % p)
    doc = read_json(p, None)
    if doc is None:
        raise TraderError("no file %s" % p)
    if isinstance(doc, dict) and symbol and symbol in doc and isinstance(doc[symbol], (dict, list)):
        return bars_from_doc(doc[symbol])
    return bars_from_doc(doc)


def upstox_intraday(key, minutes=5):
    url = "%s/v3/historical-candle/intraday/%s/minutes/%d" % (UPSTOX_API, urllib.parse.quote(key, safe=""), minutes)
    return _bars_from_upstox(json.loads(http_get(url)))


def upstox_history(key, unit, interval, start, end):
    """Upstox v3 historical candles, chunked: minute bars take at most about a
    month a request. start/end are dates, both included."""
    out = []
    step = 28 if unit == "minutes" else 365 * 5
    hi = end
    while hi >= start:
        lo = max(start, hi - _dt.timedelta(days=step - 1))
        url = "%s/v3/historical-candle/%s/%s/%d/%s/%s" % (
            UPSTOX_API, urllib.parse.quote(key, safe=""), unit, interval, hi.isoformat(), lo.isoformat())
        out.extend(_bars_from_upstox(json.loads(http_get(url))))
        hi = lo - _dt.timedelta(days=1)
        if hi >= start:
            time.sleep(0.25)
    return dedupe_bars(out)


def yahoo_chart(ysym, rng="1d", interval="5m"):
    p = "/v8/finance/chart/%s?range=%s&interval=%s" % (urllib.parse.quote(ysym, safe=""), rng, interval)
    last = None
    for host in YAHOO_HOSTS:
        try:
            doc = json.loads(http_get(host + p, tries=2))
            return doc
        except TraderError as e:
            last = e
    raise last


def intraday_bars(inst, minutes=5, offline=None):
    """Today's bars for one instrument. Upstox first; Yahoo for an NSE stock
    if Upstox fails. -> (bars, source)"""
    if offline:
        return load_offline(offline, inst["symbol"], pinned_day()), "offline file %s" % os.path.basename(offline.rstrip("/"))
    try:
        return upstox_intraday(inst["key"], minutes), "Upstox"
    except TraderError as e:
        if inst["segment"] != "NSE" or not inst.get("yahoo"):
            raise
        err = e
    try:
        return _bars_from_yahoo(yahoo_chart(inst["yahoo"], "1d", "%dm" % minutes)), "Yahoo (Upstox failed: %s)" % err
    except TraderError:
        raise err


def history_bars(inst, days=60, minutes=5, today=None, offline=None):
    """About `days` calendar days of minute bars before and including today."""
    if offline:
        return load_offline(offline, inst["symbol"], pinned_day()), "offline file %s" % os.path.basename(offline.rstrip("/"))
    today = today or now_ist().date()
    bars = upstox_history(inst["key"], "minutes", minutes, today - _dt.timedelta(days=days), today)
    try:
        if today == now_ist().date():
            bars = dedupe_bars(bars + upstox_intraday(inst["key"], minutes))
    except TraderError:
        pass
    return bars, "Upstox"


def daily_bars(inst, days=120, today=None):
    today = today or now_ist().date()
    return upstox_history(inst["key"], "days", 1, today - _dt.timedelta(days=days), today)


def closed_bars(bars, now, minutes):
    """Only bars that have finished: start + interval <= now. A bar still
    forming is never a bar."""
    step = _dt.timedelta(minutes=minutes)
    return [b for b in bars if b[0] + step <= now]


def day_bars(bars, day, start=None, end=None):
    out = [b for b in bars if b[0].date() == day]
    if start is not None:
        out = [b for b in out if b[0] >= start]
    if end is not None:
        out = [b for b in out if b[0] < end]
    return out


def on_grid(bars, minutes, anchor):
    """Drop bars that are not on the interval grid from the session open."""
    out = []
    for b in bars:
        delta = (b[0] - anchor).total_seconds()
        if delta >= 0 and delta % (minutes * 60) == 0:
            out.append(b)
    return out


def opening_range(bars, open_dt, or_minutes, minutes):
    """High/low of the first or_minutes of the session.
    -> (high, low, bars_used, bars_expected) or None when it has not closed."""
    end = open_dt + _dt.timedelta(minutes=or_minutes)
    rng = [b for b in bars if open_dt <= b[0] < end]
    expected = or_minutes // minutes
    if not rng:
        return None
    return max(b[2] for b in rng), min(b[3] for b in rng), len(rng), expected


def atr(bars, n=14):
    """Average true range of the bars given (Wilder's true range, simple mean
    of the last n). With fewer than n+1 bars it averages what there is."""
    if len(bars) < 2:
        return None
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i][2], bars[i][3], bars[i - 1][4]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    trs = trs[-n:]
    return sum(trs) / len(trs)


# --------------------------------------------------------------------------
# Charges (Zerodha's published rates; override under "charges" in the config)

def charges(segment, buy_value, sell_value, cfg=None):
    """Estimated charges of a round trip (one buy order, one sell order), in
    rupees, with the breakdown. buy_value/sell_value are turnover in rupees
    (price x quantity x point value)."""
    c = dict(DEFAULT_CONFIG["charges"])
    c.update(((cfg or {}).get("charges") or {}))
    cap = float(c["brokerage_cap_inr"])
    rate = float(c["brokerage_pct"]) / 100.0
    brokerage = min(cap, buy_value * rate) + min(cap, sell_value * rate)
    turnover = buy_value + sell_value
    if segment == "MCXO":  # MCX options: CTT on the sell premium
        brokerage = float(c["mcxo_brokerage_per_order_inr"]) * ((buy_value > 0) + (sell_value > 0))
        tax = sell_value * float(c["mcxo_ctt_sell_pct"]) / 100.0
        txn = turnover * float(c["mcxo_txn_pct"]) / 100.0
        stamp = buy_value * float(c["mcxo_stamp_buy_pct"]) / 100.0
        tax_name = "CTT"
    elif segment == "NFO":  # options: values are premium x quantity
        brokerage = float(c["nfo_brokerage_per_order_inr"]) * ((buy_value > 0) + (sell_value > 0))
        tax = sell_value * float(c["nfo_stt_sell_pct"]) / 100.0
        txn = turnover * float(c["nfo_txn_pct"]) / 100.0
        stamp = buy_value * float(c["nfo_stamp_buy_pct"]) / 100.0
        tax_name = "STT"
    elif segment == "NSE":
        tax = sell_value * float(c["nse_stt_sell_pct"]) / 100.0
        txn = turnover * float(c["nse_txn_pct"]) / 100.0
        stamp = buy_value * float(c["nse_stamp_buy_pct"]) / 100.0
        tax_name = "STT"
    else:
        tax = sell_value * float(c["mcx_ctt_sell_pct"]) / 100.0
        txn = turnover * float(c["mcx_txn_pct"]) / 100.0
        stamp = buy_value * float(c["mcx_stamp_buy_pct"]) / 100.0
        tax_name = "CTT"
    sebi = turnover * float(c["sebi_per_crore_inr"]) / 1e7
    gst = (brokerage + txn + sebi) * float(c["gst_pct"]) / 100.0
    total = brokerage + tax + txn + stamp + sebi + gst
    return {"total": round(total, 2), "brokerage": round(brokerage, 2), tax_name.lower(): round(tax, 2),
            "exchange_txn": round(txn, 2), "stamp": round(stamp, 2), "sebi": round(sebi, 2), "gst": round(gst, 2)}


# --------------------------------------------------------------------------
# Options: Black-Scholes (European, no dividends). NSE options are European.
# MCX options are written on a futures contract: Black-76, done here as
# Black-Scholes on F x e^(-rT) (fut=True), so every function takes and
# returns the FUTURE's price.
# Prices from free 5-minute bars are the last TRADE, not the bid and ask, so
# implied volatility and the Greeks here are estimates.

import math as _math

EXPIRY_CLOSE = "15:30"


def _ncdf(x):
    return 0.5 * (1.0 + _math.erf(x / _math.sqrt(2.0)))


def _npdf(x):
    return _math.exp(-0.5 * x * x) / _math.sqrt(2 * _math.pi)


def years_to_expiry(now, expiry_date, close=None):
    """Calendar years from now to the expiry time (NSE 15:30 IST; an MCX
    option gives its own, close="23:30") on the expiry day (at least one minute)."""
    if isinstance(expiry_date, str):
        expiry_date = _dt.date.fromisoformat(expiry_date)
    secs = (at(expiry_date, close or EXPIRY_CLOSE) - now).total_seconds()
    return max(secs, 60.0) / (365.0 * 86400.0)


def _spot(S, T, r, fut):
    return S * _math.exp(-r * T) if fut else S


def bs_price(S, K, T, r, sigma, typ, fut=False):
    S = _spot(S, T, r, fut)
    if T <= 0 or sigma <= 0:
        return max(0.0, S - K) if typ == "CE" else max(0.0, K - S)
    sq = sigma * _math.sqrt(T)
    d1 = (_math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / sq
    d2 = d1 - sq
    if typ == "CE":
        return S * _ncdf(d1) - K * _math.exp(-r * T) * _ncdf(d2)
    return K * _math.exp(-r * T) * _ncdf(-d2) - S * _ncdf(-d1)


def implied_vol(price, S, K, T, r, typ, fut=False):
    """Bisection on Black-Scholes; None when the premium is under the value
    of exercising now (stale or thin trades) or above what any volatility gives."""
    S = _spot(S, T, r, fut)
    lo, hi = 1e-4, 5.0
    intrinsic = max(0.0, S - K * _math.exp(-r * T)) if typ == "CE" else max(0.0, K * _math.exp(-r * T) - S)
    if price <= intrinsic + 1e-9 or price >= bs_price(S, K, T, r, hi, typ):
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if bs_price(S, K, T, r, mid, typ) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def greeks(S, K, T, r, sigma, typ, fut=False):
    """-> {delta, gamma, theta_day (rupees of premium a calendar day),
    vega (rupees of premium for 1 point of volatility)}. With fut=True, S is
    a future's price and delta and gamma are per ₹1 on the future (Black-76)."""
    if fut:
        F = S
        disc = _math.exp(-r * T)
        g = greeks(F * disc, K, T, r, sigma, typ)
        p = bs_price(F, K, T, r, sigma, typ, fut=True)
        sq = sigma * _math.sqrt(T)
        d1 = (_math.log(F / K) + 0.5 * sigma * sigma * T) / sq
        theta = r * p - disc * F * _npdf(d1) * sigma / (2 * _math.sqrt(T))
        return {"delta": g["delta"] * disc, "gamma": g["gamma"] * disc * disc, "theta_day": theta / 365.0, "vega": g["vega"]}
    sq = sigma * _math.sqrt(T)
    d1 = (_math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / sq
    d2 = d1 - sq
    gamma = _npdf(d1) / (S * sq)
    vega = S * _npdf(d1) * _math.sqrt(T) / 100.0
    common = -S * _npdf(d1) * sigma / (2 * _math.sqrt(T))
    if typ == "CE":
        delta = _ncdf(d1)
        theta = common - r * K * _math.exp(-r * T) * _ncdf(d2)
    else:
        delta = _ncdf(d1) - 1
        theta = common + r * K * _math.exp(-r * T) * _ncdf(-d2)
    return {"delta": delta, "gamma": gamma, "theta_day": theta / 365.0, "vega": vega}


def opt_T(now, o):
    """Years to expiry for an option record (instrument, entry option or plan)."""
    return years_to_expiry(now, o["expiry"], o.get("expiry_time"))


def risk_free(cfg=None):
    return float(((cfg or DEFAULT_CONFIG).get("options") or {}).get("risk_free_pct", 6.0)) / 100.0


def underlying_at(price, S, K, T, r, sigma, typ, fut=False):
    """The underlying price at which the option is worth `price` (bisection;
    calls rise with the price, puts fall). None if out of reach."""
    lo, hi = S * 0.3, S * 3.0
    f = lambda u: bs_price(u, K, T, r, sigma, typ, fut) - price  # noqa: E731
    flo, fhi = f(lo), f(hi)
    if flo * fhi > 0:
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        fm = f(mid)
        if (fm > 0) == (fhi > 0):
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


def bar_at(bars, start):
    """The bar that starts at `start`, else the last one before it (and whether
    it is older), from one instrument's bars. -> (bar or None, stale)"""
    same = [b for b in bars if b[0] == start]
    if same:
        return same[-1], False
    before = [b for b in bars if b[0] < start and b[0].date() == start.date()]
    return (before[-1], True) if before else (None, False)


# --------------------------------------------------------------------------
# Desktop notifications

def notify(title, text, cfg=None):
    """A desktop notification with a sound: macOS (osascript) or Linux
    (notify-send). Off with "notify": false or TRADER_INDIA_NO_NOTIFY=1.
    The text goes in as arguments, never into the script, so nothing in it
    can run. -> True if one was shown."""
    import shutil
    import subprocess
    if os.environ.get("TRADER_INDIA_NO_NOTIFY") or not (cfg or DEFAULT_CONFIG).get("notify", True):
        return False
    title, text = str(title)[:120], str(text)[:400]
    try:
        if sys.platform == "darwin" and shutil.which("osascript"):
            subprocess.run(["osascript", "-e", "on run argv", "-e",
                            'display notification (item 2 of argv) with title (item 1 of argv) sound name "Glass"',
                            "-e", "end run", title, text], timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", title, text], timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    return False


# --------------------------------------------------------------------------
# Small shared helpers for the command-line tools

def die(msg, code=1):
    sys.stdout.write(msg.rstrip() + "\n")
    sys.exit(code)


def run(main):
    """Run a tool's main(), turning a TraderError into one plain line, exit 1."""
    try:
        sys.exit(main())
    except TraderError as e:
        die(str(e))
    except KeyboardInterrupt:
        die("stopped")


def stdout_utf8():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
