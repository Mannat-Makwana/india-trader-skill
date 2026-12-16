---
name: india-alerts
description: >-
  Price Alerts for NSE stocks, options, indices and MCX futures. Rings, in
  the chat and as a desktop notification, when a price, stop, target, time
  or opening bell hits. Turns the trade plan into alerts in one go (stop,
  target, "flat by"; for an option also its stock's levels), plus above / below levels, percent moves from the previous close,
  any time of day, and the NSE or MCX opening bell, each ringing once. Knows
  NSE and MCX sessions in IST (MCX's evening-only days and its close moving
  with US daylight saving time), reads free Upstox 1-minute candles (a stop
  counts as hit when any bar since the alert traded through it), and writes
  trader-india/prices.json for sizing and the risk check. Use when the user
  says "alert me when", "tell me if RELIANCE hits", "watch my stop", "watch
  my trade", "remind me to square off by 3:10", "is the market open", "is
  MCX open", "when does the market open", "get me a price", or right after
  /india-exit writes a plan.
argument-hint: "[add | check | quote | list | status]"
---

# india-alerts

Price Alerts watch the trade so the user does not have to stare at it. Each
alert rings once. A ring is information, not an order: getting out is a new
ticket through `/india-risk` and `/india-broker`.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --from-plan              # stop, target and flat-by from the plan
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add RELIANCE --above 1300
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add CRUDEOIL --below 7050
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add GOLDM --pct -1.5          # from the previous close
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add RELIANCE26DEC1280CE --below 25   # an option's premium
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add NIFTY --above 26000       # an index
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add TCS --at 15:05            # a time, IST
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add MCX:SILVERM --bell        # the next MCX open
python3 "${CLAUDE_SKILL_DIR}/alerts.py" check                         # ring what hit, once each
python3 "${CLAUDE_SKILL_DIR}/alerts.py" check --write                 # and save prices for india-budget/india-risk
python3 "${CLAUDE_SKILL_DIR}/alerts.py" quote RELIANCE --write        # one price -> trader-india/prices.json
python3 "${CLAUDE_SKILL_DIR}/alerts.py" list | remove --id 3 | clear
python3 "${CLAUDE_SKILL_DIR}/alerts.py" status                        # is NSE / MCX open, next open
```

`--now` pins the clock (IST); `--offline FILE` reads saved bars.

## What it reads and writes

| file | what |
| --- | --- |
| `trader-india/plan.json` | the stop, target and flat-by time, for `--from-plan` |
| `trader-india/alerts.json` | the alerts and when each rang |
| `trader-india/prices.json` | `quote --write` / `check --write`: last price and its time, fresh for 15 minutes |
| Upstox candles | today's 1-minute bars (public, no login); Yahoo for an NSE stock if Upstox fails |

## How it decides

- **A price** is the close of the last COMPLETED 1-minute bar: close to live,
  not a live quote. Say so when a minute matters.
- **Stop / below** rings when any 1-minute bar since the alert was set has a
  low at or under the level. **Target / above**: a high at or over it. So a
  check every 5 minutes still catches a spike in between.
- **Percent** compares the last close with the previous session's close.
- **Time** rings at or after the time (IST) on its day. **Bell** rings once
  the segment's next session has opened (MCX evening-only days open at 17:00).
- Each alert rings once and stays in the list marked "rang".

## Steps

1. Right after `/india-exit`: `alerts.py add --from-plan`. Read back the three alerts.
2. While the trade is open, run `alerts.py check --write` on a `/loop` every
   1 to 5 minutes (or when the user asks). Say each RING plainly.
3. On a STOP ring: the stop-loss order (live) or the plan (paper) is out;
   record the fill with `/india-broker` (`ticket.py fill`).
4. On a TARGET ring or the flat-by ring: offer `/india-broker` flatten for a
   new exit ticket. Never place it from the loop: the user says yes.
5. `alerts.py status` answers "is the market open".

## Example

The RELIANCE plan of 2026-12-11 (stop 1,276.40, target 1,299.50, flat by 15:10):

```
== 10:30   Nothing hit (3 alerts waiting, checked 10:30 IST).
== 13:00   RING #1 RELIANCE traded at or below 1,276.40 (low 1,274.40 in the 10:50 bar): STOP
== 15:11   RING #3 it is 15:10 IST: flat by 15:10: close RELIANCE, win or lose
```

## What it never does

It never places, changes or cancels an order, never calls a price live,
and never rings the same alert twice.

## Options, time zones and notifications

- For an option plan, `--from-plan` adds five alerts: the premium's stop and
  target, the flat-by time, and the stock's (or index's) own stop and
  target levels. The premium can reach its stop first, through time decay.
- Times show in the user's zone when `display_tz` is set (`15:55 EAT/18:25 IST`).
  `--at` always takes IST.
- Each ring also shows a desktop notification with a sound (macOS, or Linux
  notify-send). `"notify": false` or `TRADER_INDIA_NO_NOTIFY=1` turns it off.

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
