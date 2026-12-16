---
name: india-scanner
description: >-
  Chart Scanner for NSE stocks, NSE indices and MCX commodities. Builds the
  list of NSE stocks from Upstox's public instrument file (ETFs left out)
  plus the non-agri MCX futures (or, with --segment fno, only the stocks and
  indices that have options), runs a pre-market scan of daily closes (20-day
  closing-high breakout, bull flag, reclaimed the 20-day average, oversold,
  oversold bounce) and an intraday opening-range breakout scan on 5-minute
  bars (for F&O names also breakdowns, for puts), then writes
  trader-india/watchlist.json for india-news and india-entry. Free data. Use when the user says "scan the
  market", "scan NSE", "find me setups", "what is breaking out", "opening
  range breakouts", "scan commodities", "scan MCX", "oversold stocks",
  "pre-market scan", "scan F&O stocks", "option stocks breaking out",
  "build my watchlist", "what should I look at today", or
  at the start of a trading day before /india-news.
argument-hint: "[universe | daily | orb] [--segment nse|mcx|fno|all] [--direction up|down|both] [--at HH:MM]"
---

# india-scanner

The Chart Scanner is the first step of an intraday trade. It reads free
charts and lists the ones that match a rule. That is all it does. A scan is
a list of charts that match a rule, not a list of things to buy, and a setup
is not a prediction.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe                          # -> trader-india/universe.txt
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily                             # before 9:15 -> trader-india/watchlist.json
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --segment mcx               # only MCX futures
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --symbols RELIANCE,TCS,INFY # or --watchlist FILE, --limit 300
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb                               # after 9:35 IST (NSE), 9:20 (MCX)
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --at 10:15 --segment nse      # cut the clock at 10:15 IST
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --commodities CRUDEOIL,GOLDM,NATURALGAS
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --segment fno               # only stocks with options, plus NIFTY, BANKNIFTY, ...
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --segment fno --direction both   # breakouts (calls) and breakdowns (puts)
```

Flags: `--min-price 50` (₹), `--min-turnover-cr 10` (daily: last session's
price x volume in crore; orb: 0), `--or-minutes 15`, `--max-confirm 200`,
`--now "2026-12-11 10:15"` (IST) to pin the clock, `--offline PATH` (a folder
of saved bar files), `--no-write`, `--show N`, `--json`, `--include-etfs`.
Exit code 0 when the scan found something, 1 when it found nothing or could
not run (the reason is one plain line).

## What it reads and writes

| file | what |
| --- | --- |
| `trader-india/universe.txt` | `universe`: one `SYMBOL\|Name` a line, then `MCX:SYMBOL\|Name`. `daily` and `orb` read the NSE lines |
| `trader-india/watchlist.json` | `daily` and `orb`: `mode`, `as_of`, `segment`, counts, `hits[]` (`symbol`, `segment`). india-news and india-entry read it |
| `trader-india/config.json` | the entry window per segment (`nse`, `mcx`) |
| `trader-india/cache/` | Upstox's instrument lists, refreshed once a day |

## Data

- **NSE stock list**: Upstox's public instrument file (assets.upstox.com, no
  login): about 2,800 NSE equities, ETFs and mutual-fund units left out by
  name. NSE's own site blocks scripts.
- **NSE daily and 5-minute closes**: Yahoo Finance's spark endpoint, 20
  symbols a request (`RELIANCE.NS`, `M&M.NS`). Liquidity from its meta:
  price and the last session's volume. About 140 requests for the whole list.
- **Real highs and lows** of each breakout candidate, and every MCX future:
  Upstox's public candle API (no login), one request each.
- **MCX**: the front-month contract of each commodity, rolled to the next
  month when it expires within `rollover_days` (3). Always say the contract.
- Free, unofficial and can lag. Bars are 5-minute bars, never ticks.

## The daily scan (before the open)

Setups, on daily closes (spark has no highs or lows):

| setup | the rule on closes |
| --- | --- |
| `breakout_20d` | the last close is above every close of the 20 sessions before it |
| `bull_flag` | up more than 10% over the 10 sessions before the last 5, then the last 5 closes inside a 5% range |
| `reclaim_ma20` | the close before was under its 20-day average, the last close is above it |
| `oversold` | RSI 14 (Wilder) under 30 |
| `oversold_bounce` | RSI 14 was under 30 the session before and the last close is up |

During the NSE session today's bar is left out (it is not a close until
15:30). Hits are listed most traded first (price x volume).

## The opening-range breakout scan (during the session)

The opening range is the first 15 minutes: NSE 9:15 to 9:30, MCX 9:00 to
9:15 (17:00 to 17:15 on an evening-only day). A hit is the first completed
5-minute bar to CLOSE above the range high.

1. NSE stage 1, every symbol: spark closes of today's 5-minute bars. A chart
   goes on only if a completed bar after the range closed at or above the
   highest close of the range (a necessary condition: nothing is lost).
   A chart missing a bar (a halt, a thin stock) is not usable.
2. NSE stage 2, each candidate: Upstox's 5-minute candles with real highs and
   lows, at most `--max-confirm` (200), most traded first. It prints
   PARTIAL with the count it skipped.
3. MCX: each commodity's Upstox candles directly (14 by default).

Before the first bar after the range closes, on a weekend or holiday, or
after the last entry time, it says so in one line and writes nothing.

## F&O names and breakdowns

`--segment fno` scans only the stocks that have NSE options (about 200, from
Upstox's F&O file) plus the indices with options (NIFTY, BANKNIFTY,
FINNIFTY, MIDCPNIFTY, NIFTYNXT50; index bars from Upstox). `--direction
down` or `both` also lists breakdowns: the first completed bar to close
BELOW the range low. A breakdown can only be traded by buying a put, so it
needs `--segment fno`. Each hit says which side: `-> a call (CE)` or `-> a
put (PE)`; hand it to `/india-entry SYMBOL --option CE|PE`.

## Steps

1. Once a week: `scan.py universe`.
2. Before 9:15 IST: `scan.py daily`. Tell the user the counts (fetched,
   passed the floor, matched) and the top few by setup.
3. After 9:35 IST: `scan.py orb`. Tell the user how many usable charts broke
   their range and when; a later hit is closer to the price now.
4. The user picks one. Hand it on: `/india-news SYMBOL`, then
   `/india-entry SYMBOL`. Never pick for them.

## Example

Friday 2026-12-11, 10:15 IST, on the repo's saved charts:

```
python3 scan.py orb --offline tests/fixtures --now "2026-12-11 10:15"
Fetched 4 charts; 4 usable.
1 of 4 usable charts closed above their opening-range high by 10:15 IST:
  09:40  RELIANCE       1,284.10  range 1,269.00 to 1,283.90  +0.02% over
```

## Rules

- Say what was scanned: how many symbols, how many charts came back, how many
  were usable, and the time of the data.
- Say "matched a rule", never "a buy", "a winner" or "a good trade".
- Never print a P&L, a return or a profit figure.
- A hit is stale once the price has moved on. Re-run before acting on it.

## What it never does

It never places, sizes or checks an order, never says which stock or
commodity to buy, never calls the data real time, and never promises that a
setup works.

## Safety

- Education and tooling, not financial advice, and not SEBI-registered research or advice. A PASS is a
  rules check, not a recommendation. SEBI's own study found about 7 in 10 individual intraday equity
  traders lost money in FY2022-23; this pack does not change that.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except india-broker, and only when all three hold: india-risk
  passed that exact order today, the user typed an explicit yes for that one ticket in the chat, and the
  user clicked Allow once on Claude's own card for each Kite `place_order` call (the order tools set to
  "Needs approval", never "Always allow").
- Options only when `"allow_options": true` is in the user's own config and the user confirms, and only
  buying calls and puts, never writing them (SEBI: 91% of individual F&O traders lost money in FY25).
  No short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the MCP server's config, never in the chat.
