---
name: india-entry
description: >-
  Entry Timer for NSE stocks and MCX futures. Watches a setup bar by bar and
  tells you the moment to get in. Reads free Upstox 1-minute or 5-minute
  candles, builds the opening range (the first 15 minutes: NSE 9:15-9:30,
  MCX 9:00-9:15, or from a time you give, like 18:30 for the MCX evening)
  and calls the entry on the first completed bar that CLOSES above the range
  high, or above a level you give, with an optional volume check. Says
  waiting and how far, triggered with the time and price, expired, or not
  open yet, and writes trader-india/entry.json for /india-exit. Long side
  only. It never places an order. Use when the user says "tell me when to
  get in", "watch RELIANCE", "watch crude", "has it broken out", "did it
  break the opening range", "entry signal", "time my entry", "check my
  watchlist", or after /india-scanner and /india-news, before /india-exit.
argument-hint: "[SYMBOL] [--setup orb|level] [--interval 5|1] [--or-start HH:MM]"
---

# india-entry

The Entry Timer turns a setup into one moment: the bar that confirms it. It
waits for each bar to finish. A price that pokes above the high in the
middle of a bar is not an entry. A bar that CLOSES above it is. Then it says
the time and the price, writes them down for the Exit Planner, and stops.
It never buys anything.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE                 # 15-minute range, 5-minute bars
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --write         # also save trader-india/entry.json
python3 "${CLAUDE_SKILL_DIR}/entry.py" check CRUDEOIL                 # MCX: the front-month future
python3 "${CLAUDE_SKILL_DIR}/entry.py" check CRUDEOIL --or-start 18:30   # range from 18:30 IST
python3 "${CLAUDE_SKILL_DIR}/entry.py" check TCS --setup level --level 3450
python3 "${CLAUDE_SKILL_DIR}/entry.py" check GOLDM --interval 1 --min-volume-x 1.5
python3 "${CLAUDE_SKILL_DIR}/entry.py" watch RELIANCE --until 14:45   # one line per closed bar
python3 "${CLAUDE_SKILL_DIR}/entry.py" watchlist                      # every hit in trader-india/watchlist.json
```

Symbols: an NSE symbol (`RELIANCE`, `M&M`, `BAJAJ-AUTO`) or an MCX commodity
(`CRUDEOIL`, `CRUDEOILM`, `NATURALGAS`, `NATGASMINI`, `GOLD`, `GOLDM`,
`SILVER`, `SILVERM`, `SILVERMIC`, `COPPER`, `ZINC`, `ALUMINIUM`, `LEAD`,
`NICKEL`, ...). `NSE:` / `MCX:` prefixes work. For MCX: `--contract
CRUDEOIL27JANFUT` or `--next` picks another month.

Other flags: `--or-minutes N`, `--json`, `--offline FILE` (a saved Upstox or
Yahoo bar file, `.gz` ok), `--now "2026-12-11 09:41"` (IST) to replay a day.
`watch` with `--now` or `--offline` replays the day without waiting.

## What it reads and writes

| file | what |
| --- | --- |
| `trader-india/watchlist.json` | the scanner's hits, for `watchlist` |
| `trader-india/config.json` | per segment: `or_minutes`, the entry window, `flat_by` (see india-budget) |
| Upstox candle API | today's bars, public, no login; Yahoo for an NSE stock if Upstox fails |
| `trader-india/entry.json` | with `check --write`, or when `watch` triggers: symbol, contract, setup, status, time, bar, price, level, range |

## The rule

- **Opening range (orb).** High and low of the first 15 minutes of the
  session: NSE 9:15, 9:20 and 9:25 bars; MCX 9:00 to 9:15. On an NSE holiday
  MCX trades the evening only, from 17:00, and the range starts there.
  `--or-start 18:30` starts it later (many commodity traders use the US open).
- **Level.** A price you give, like a 20-day high from `/india-scanner`.
- **The trigger** is the first completed bar after the range that CLOSES
  above the level. A wick above is not a trigger; a close at the level is not
  above it. The time is that bar's close time (the 09:35 bar closes 09:40).
- **Only closed bars count.** A bar is closed when the clock passes its start
  plus 5 (or 1) minutes. Yahoo's live tick is never a bar.
- **Volume, if you want it.** `--min-volume-x 1.5` also needs the trigger
  bar's volume at 1.5x the range bars' average.
- **Time limits.** NSE: no entries before 9:30 or after 14:45 (config). MCX:
  from 15 minutes after the open to 60 minutes before the close. MCX closes
  23:30 while the US is on daylight saving time, 23:55 otherwise; the tool
  works this out.
- **What it says.** Waiting (and how far), triggered, expired, no data, not
  open yet, range still forming, or closed (weekend, NSE/MCX holiday).

## Steps

1. Get the symbol from the user, or run `entry.py watchlist` after
   `/india-scanner`. Check `/india-news` for it first.
2. Run `entry.py check SYMBOL`. Tell the user the status in one line.
   For MCX, say the contract and its expiry.
3. To wait for it, run `entry.py watch SYMBOL` in the background, or `entry.py
   check SYMBOL --write` on a `/loop` every 5 minutes. `watch` exits 0 on the
   trigger (and writes `trader-india/entry.json`) or 1 when the setup
   expires. Keep the computer awake while it watches.
4. When it triggers, say the time and the price, and that nothing was
   placed. If the trigger is more than a bar old, say that: a late entry is a
   different trade.
5. Hand off to `/india-exit` to set the stop and target BEFORE anything is bought.

## Example

RELIANCE, Friday 2026-12-11, 5-minute bars (the repo's saved data). At
09:41 IST:

```
Opening range 09:15-09:30: high 1,283.90, low 1,269.00 (3 of 3 bars).
TRIGGERED 09:40 IST at 1,284.10: the 09:35 bar (bar 5) closed above 1,283.90 (+0.02%).
This is the moment to get in, if you take the trade. Nothing was placed.
```

At 09:37 the same bar was still forming, so it said WAITING.

## Rules

- Bar by bar, on free 1-minute or 5-minute bars. They can lag. Say so when a
  minute matters.
- A signal is information, not an order, and not a promise.
- Long side only. If the user wants a short, say this pack plans longs only.
- One trigger per setup per day: the first close above.
- Never call an entry early because a bar looks like it will close above.

## What it never does

It never places an order, never sizes a position, never sets the stop (that
is `/india-exit`), never moves the level after the fact, and never counts a
bar that has not closed. It never runs `/india-broker` from a background
watch: nobody is there to say yes.

## Safety

- Education and tooling, not financial advice, and not SEBI-registered research or advice. A PASS is a
  rules check, not a recommendation. SEBI's own study found about 7 in 10 individual intraday equity
  traders lost money in FY2022-23; this pack does not change that.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except india-broker, and only when all three hold: india-risk
  passed that exact order today, the user typed an explicit yes for that one ticket in the chat, and the
  user clicked Allow once on Claude's own card for each Kite `place_order` call (the order tools set to
  "Needs approval", never "Always allow").
- No options, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the MCP server's config, never in the chat.
