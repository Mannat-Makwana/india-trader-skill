"""Shared core for the India Trader skill pack (NSE stocks and MCX commodities).

Standard-library Python 3.8+. Every tool in the pack imports this module from
the sibling `india-core/` folder. It holds what all of them agree on:

  * the clock: India Standard Time (UTC+5:30, no daylight saving), worked out
    here, never from the computer's time zone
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
  - Charges: zerodha.com/charges, read 2026-12-16.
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

VERSION = "1.0.0"
UA = "india-trader-skill/1.0 (+https://github.com/Mannat-Makwana/india-trader-skill)"
IST = _dt.timezone(_dt.timedelta(hours=5, minutes=30), "IST")

UPSTOX_INSTRUMENTS = "https://assets.upstox.com/market-quote/instruments/exchange/%s.json.gz"
UPSTOX_API = "https://api.upstox.com"
YAHOO_HOSTS = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")


class TraderError(Exception):
    """A plain one-line reason the tool cannot go on."""


# --------------------------------------------------------------------------
# The clock

def now_ist(override=None):
    """Now in IST, or the pinned clock --now "YYYY-MM-DD HH:MM" (IST)."""
    if override:
        return parse_ist(override)
    return _dt.datetime.now(IST)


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
    if segment == "NSE":
        if key in nse_h:
            return dict(base, kind="closed", open=None, close=None, why="NSE holiday: " + nse_h[key])
        return dict(base, kind="normal", open=NSE_OPEN, close=NSE_CLOSE, why="normal market")
    if segment == "MCX":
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
    "charges": {
        "brokerage_pct": 0.03, "brokerage_cap_inr": 20,
        "nse_stt_sell_pct": 0.025, "nse_txn_pct": 0.00307, "nse_stamp_buy_pct": 0.003,
        "mcx_ctt_sell_pct": 0.01, "mcx_txn_pct": 0.0021, "mcx_stamp_buy_pct": 0.002,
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
        return cfg
    if not isinstance(user, dict):
        raise TraderError("%s is not a JSON object" % p)
    cfg = _merge(DEFAULT_CONFIG, user)
    cfg["_source"] = shown(p)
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
    if segment == "NSE":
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


def instruments(exchange, max_age_hours=20):
    """The compact NSE equity map or MCX futures list, cached in
    trader-india/cache/ and refreshed once a day."""
    name = {"NSE": "nse_eq.json", "MCX": "mcx_fut.json"}[exchange]
    p = os.path.join(cache_dir(), name)
    doc = read_json(p, None)
    fresh = doc is not None and (time.time() - doc.get("fetched_at", 0)) < max_age_hours * 3600
    if fresh or (doc is not None and os.environ.get("TRADER_INDIA_NO_NET")):
        return doc["items"]
    try:
        rows = _download_instruments(exchange)
    except TraderError:
        if doc is not None:
            return doc["items"]  # stale beats nothing; the contract dates still say how old
        raise
    items = compact_nse(rows) if exchange == "NSE" else compact_mcx(rows)
    write_json(p, {"source": UPSTOX_INSTRUMENTS % exchange, "fetched_at": time.time(), "items": items})
    return items


def parse_symbol(text):
    """"NSE:RELIANCE" / "MCX:CRUDEOIL" / "reliance" -> (segment or None, SYMBOL)."""
    t = str(text or "").strip().upper()
    seg = None
    if ":" in t:
        seg, t = t.split(":", 1)
        seg = {"NSE": "NSE", "MCX": "MCX", "BSE": "BSE"}.get(seg, seg)
    if t.endswith(".NS"):
        seg, t = "NSE", t[:-3]
    t = ALIASES.get(t, t)
    if not SYMBOL_RE.match(t):
        raise TraderError('"%s" is not an NSE symbol or an MCX commodity' % text)
    if seg is None:
        seg = "MCX" if t in COMMODITIES or t in AGRI else "NSE"
    if seg not in ("NSE", "MCX"):
        raise TraderError("%s: only NSE stocks and MCX commodities are supported" % text)
    return seg, t


def kite_mcx_symbol(underlying, expiry):
    """Zerodha's MCX futures trading symbol: CRUDEOIL + 27 + JAN + FUT.
    Always confirm it with Kite's search_instruments before an order."""
    return "%s%02d%sFUT" % (underlying, expiry.year % 100, MONTHS[expiry.month - 1])


def resolve(text, day=None, cfg=None, contract=None, next_month=False):
    """A symbol the user typed -> one instrument:
    {symbol, segment, exchange, key, yahoo, name, tick, point_value, unit,
     qty_unit ("shares" | "lots"), contract, expiry, kite_symbol, note}"""
    seg, sym = parse_symbol(text)
    day = day or now_ist().date()
    cfg = cfg or DEFAULT_CONFIG
    if seg == "NSE":
        eq = instruments("NSE")
        row = eq.get(sym)
        if not row:
            raise TraderError("%s is not an NSE equity symbol in Upstox's list (check the spelling, e.g. M&M, BAJAJ-AUTO)" % sym)
        return {"symbol": sym, "segment": "NSE", "exchange": "NSE", "key": row["key"], "yahoo": sym + ".NS",
                "name": row.get("name") or sym, "short": row.get("short") or "", "isin": row.get("isin"),
                "tick": row.get("tick") or 0.05, "point_value": 1, "unit": "share", "qty_unit": "shares",
                "contract": None, "expiry": None, "kite_symbol": sym, "note": None}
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
            "kite_symbol": kite_mcx_symbol(sym, c["expiry"]), "note": note}


def describe(inst):
    if inst["segment"] == "NSE":
        return "%s (NSE, %s)" % (inst["symbol"], inst["name"])
    return "%s (MCX %s, expires %s; %s a lot moves %s per ₹1)" % (
        inst["symbol"], inst["contract"], inst["expiry"], inst["name"], inr(inst["point_value"], 0))


# --------------------------------------------------------------------------
# Bars: [start (IST datetime), open, high, low, close, volume]

def _bars_from_upstox(doc):
    if not isinstance(doc, dict) or doc.get("status") not in ("success", None) or "data" not in doc:
        errs = (doc or {}).get("errors") if isinstance(doc, dict) else None
        raise TraderError("Upstox: %s" % ((errs or [{}])[0].get("message") or "unexpected answer"))
    out = []
    for c in (doc.get("data") or {}).get("candles") or []:
        if c is None or len(c) < 6 or c[4] is None:
            continue
        out.append([parse_ist(c[0]), float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5] or 0)])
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
        return [[parse_ist(b[0])] + [float(x) for x in b[1:6]] for b in doc["bars"]]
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
    d["bars"] = [[b[0].isoformat()] + [round(x, 4) for x in b[1:6]] for b in bars]
    return d


def load_offline(p, symbol=None):
    """A saved bar file, or a folder holding SYMBOL.json(.gz)."""
    if os.path.isdir(p):
        if not symbol:
            raise TraderError("--offline %s is a folder: name the symbol" % p)
        for name in (symbol + ".json", symbol + ".json.gz"):
            q = os.path.join(p, name)
            if os.path.exists(q):
                return bars_from_doc(read_json(q))
        raise TraderError("no %s.json in %s" % (symbol, p))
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
        return load_offline(offline, inst["symbol"]), "offline file %s" % os.path.basename(offline.rstrip("/"))
    try:
        return upstox_intraday(inst["key"], minutes), "Upstox"
    except TraderError as e:
        if inst["segment"] != "NSE":
            raise
        err = e
    try:
        return _bars_from_yahoo(yahoo_chart(inst["yahoo"], "1d", "%dm" % minutes)), "Yahoo (Upstox failed: %s)" % err
    except TraderError:
        raise err


def history_bars(inst, days=60, minutes=5, today=None, offline=None):
    """About `days` calendar days of minute bars before and including today."""
    if offline:
        return load_offline(offline, inst["symbol"]), "offline file %s" % os.path.basename(offline.rstrip("/"))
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
    if segment == "NSE":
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
