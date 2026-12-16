---
name: india-entry
description: >-
  Entry Timer for NSE stocks, NSE and MCX options and MCX futures. Watches a setup
  bar by bar and tells you the moment to get in. Reads free Upstox 1- or
  5-minute candles, builds the opening range (the first 15 minutes, or from
  a time you give, or the US open of a commodity) and calls the entry on the
  first completed bar that CLOSES above the range high or a level you give.
  With --option CE it buys a call on the stock or index at the trigger; with
  PE it waits for a close BELOW the range low and buys a put. Watches several
  symbols on 1- and 5-minute bars at once, notifies on the desktop, shows
  times in your own zone (e.g. EAT) and saves each trigger for /india-exit.
  It never places an order. Use when the user says "tell me when to get in",
  "watch RELIANCE", "watch crude and gold", "has it broken out", "did it
  break the opening range", "buy a call when NIFTY breaks out", "entry
  signal", "check my watchlist", or after /india-scanner and /india-news.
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
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --write         # also save the trigger for /india-exit
python3 "${CLAUDE_SKILL_DIR}/entry.py" check CRUDEOIL --or-start us-open   # range from crude's US open (19:30 IST in winter)
python3 "${CLAUDE_SKILL_DIR}/entry.py" check CRUDEOIL --or-start 18:00     # or any HH:MM IST
python3 "${CLAUDE_SKILL_DIR}/entry.py" check TCS --setup level --level 3450
python3 "${CLAUDE_SKILL_DIR}/entry.py" check NIFTY --option CE        # buy a call on NIFTY at the breakout
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --option PE --strike otm1   # a put, on a close below the range low
python3 "${CLAUDE_SKILL_DIR}/entry.py" watch CRUDEOILM,GOLDM,SILVERM --interval 1,5   # several at once, 1- and 5-minute bars
python3 "${CLAUDE_SKILL_DIR}/entry.py" watch RELIANCE --until 14:45 --keep-going      # don't stop at the first trigger
python3 "${CLAUDE_SKILL_DIR}/entry.py" list                           # today's saved triggers
python3 "${CLAUDE_SKILL_DIR}/entry.py" watchlist                      # every hit in trader-india/watchlist.json
```

Symbols: an NSE stock (`RELIANCE`, `M&M`, `BAJAJ-AUTO`), an index (`NIFTY`,
`BANKNIFTY`, `FINNIFTY`, `MIDCPNIFTY`: a signal only, traded through its
options), an option (`RELIANCE26DEC1280CE`, `"NIFTY 25700 CE"`: its own
premium chart is the signal), or an MCX commodity (`CRUDEOIL`, `CRUDEOILM`,
`NATURALGAS`, `GOLD`, `GOLDM`, `SILVER`, `SILVERM`, `COPPER`, `ZINC`, ...).
For MCX: `--contract CRUDEOIL27JANFUT` or `--next` picks another month.

Other flags: `--or-minutes N`, `--min-volume-x 1.5`, `--expiry near|next|DATE`,
`--json`, `--now "2026-12-11 09:41"` (IST) to replay a day, `--offline FILE`
(saved Upstox/Yahoo JSON, `.gz` ok, or bars pasted into a `.csv`/`.txt`),
`--option-offline FOLDER`. `watch` with `--now` or `--offline` replays the
day without waiting.

## Times in your zone

Every time is shown in India time (IST) unless the user's config has
`"display_tz": "Africa/Nairobi"` (any IANA zone name) or the environment has
`TRADER_INDIA_TZ`. Then it reads `15:55 EAT/18:25 IST`: the user's time, then
India's. Flags such as `--or-start`, `--until` and `--now` always take IST.
EAT is IST minus 2:30.

## Notifications

When a watch triggers it prints the line and shows a desktop notification
with a sound (macOS, or Linux with notify-send). `"notify": false` in the
config, or `TRADER_INDIA_NO_NOTIFY=1`, turns that off. In the chat, post the
trigger as soon as the background task ends.

## What it reads and writes

| file | what |
| --- | --- |
| `trader-india/watchlist.json` | the scanner's hits, for `watchlist` (breakdowns watch for a put) |
| `trader-india/config.json` | per segment: `or_minutes`, the entry window, `flat_by`; `display_tz`, `notify`, `options` |
| Upstox candle API | today's bars, public, no login (stocks, indices, options with open interest, MCX); Yahoo as a fallback for a stock |
| `trader-india/entries/SYMBOL-5m.json` | each trigger (or check `--write`), per symbol and bar size: `/india-exit --from SYMBOL` reads it |
| `trader-india/entry.json` | the latest of them, for tools that read one entry |

## The rule

- **Opening range (orb).** High and low of the first 15 minutes of the
  session: NSE 9:15 to 9:30; MCX 9:00 to 9:15 (on an NSE holiday MCX trades
  the evening only, from 17:00). `--or-start HH:MM` starts it later.
  `--or-start us-open` uses the commodity's US open: crude and natural gas
  09:00 New York, gold 08:20, silver 08:25, copper 08:10. That is 18:30 IST
  in US summer and 19:30 IST in US winter for crude; the tool works it out.
- **Level.** A price you give, like a 20-day high from `/india-scanner`.
- **The trigger** is the first completed bar after the range that CLOSES
  above the level (for `--option PE`: below the range low). A wick is not a
  trigger; a close at the level is not past it. The time is that bar's
  close time (the 09:35 bar closes 09:40).
- **Only closed bars count.** A bar is closed when the clock passes its start
  plus 5 (or 1) minutes. Yahoo's live tick is never a bar.
- **Options.** At the trigger it picks the contract at the trigger price (at
  the money, the near expiry, skipping any within 2 days) and reads its last
  trade in the same bar, with its volume, open interest, implied volatility
  and delta. A strike with no trade by then is refused as too thin.
- **Time limits.** NSE: no entries before 9:30 or after 14:45 (config). MCX:
  from 15 minutes after the open to 60 minutes before the close (23:30 in US
  summer, 23:55 in winter).
- **What it says.** Waiting (and how far), triggered, expired, no data, not
  open yet, range still forming, or closed (weekend, NSE/MCX holiday).

## Steps

1. Get the symbol from the user, or run `entry.py watchlist` after
   `/india-scanner`. Check `/india-news` for it first.
2. Run `entry.py check SYMBOL`. Tell the user the status in one line, in
   their time zone. For MCX, say the contract and its expiry; for an option,
   which contract it would buy.
3. To wait, run `entry.py watch SYM1,SYM2 --interval 1,5` in the background.
   It ends on the first trigger (exit 0) and prints a `resume:` line to keep
   watching the rest; with `--keep-going` it runs to `--until`. Exit 1: all
   expired. Keep the computer awake while it watches (on a Mac, start it
   under `caffeinate -i`, and keep it plugged in): a sleeping computer
   pauses the watch. At the cutoff it always checks the bars up to it, so a
   breakout during a sleep is still found, marked "Found late".
4. When it triggers, say the time and the price, and that nothing was
   placed. If the trigger is more than a bar old, say that: a late entry is
   a different trade, with a different stop distance.
5. Hand off to `/india-exit --from SYMBOL` to set the stop and target BEFORE
   anything is bought.

## Example

RELIANCE, Friday 2026-12-11, 5-minute bars (the repo's saved data). At
09:41 IST:

```
Opening range 09:15 IST to 09:30 IST: high 1,283.90, low 1,269.00 (3 of 3 bars).
TRIGGERED 09:40 IST at 1,284.10: the 09:35 IST bar (bar 5) closed above 1,283.90 (+0.02%).
```

With `--option CE` it adds: RELIANCE26DEC1280CE at 32.95 in the same bar,
implied volatility 25.2%, delta 0.56, 18 days to expiry, lot 500.

## Rules

- Bar by bar, on free 1-minute or 5-minute bars. They can lag. Say so when a
  minute matters. An option's price is its last trade, not the bid or ask.
- A signal is information, not an order, and not a promise.
- Buying only: a stock or future on a breakout, a call (CE) on a breakout, a
  put (PE) on a breakdown. Never a short sale, never writing an option.
- One trigger per setup per day: the first close past the level.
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
- Options only when `"allow_options": true` is in the user's own config and the user confirms, and only
  buying calls and puts, never writing them (SEBI: 91% of individual F&O traders lost money in FY25).
  No short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the MCP server's config, never in the chat.
