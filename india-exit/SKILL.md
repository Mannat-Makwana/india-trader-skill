---
name: india-exit
description: >-
  Exit Planner for NSE stocks and MCX futures. Sets your stop and your target
  before you enter, so you know when to get out. Reads the entry from
  india-entry (or a price you give), puts the stop at the opening-range
  midpoint by default (or the range low, your price, a percent, or a multiple
  of the ATR), rounds it down to the instrument's tick, and sets the target at
  2R (or 1R, or your price). Refuses a stop at or above the entry, a target at
  or below it, or a stop too tight to survive the spread, and says why. Sets
  the flat-by time (NSE 15:10 IST, MCX 30 minutes before its close). Writes
  trader-india/plan.json for the Time Machine, the Budget Manager and Price
  Alerts. Long side only. Use when the user says "where's my stop", "set my
  stop and target", "plan the exit", "when do I get out", "stop loss",
  "what's my R", "risk reward", or right after /india-entry triggers.
argument-hint: "[--stop or-mid|or-low|price:X|pct:X|atr:K] [--target 2R|1R|price:X]"
---

# india-exit

The Exit Planner decides how a trade ends before it starts. The stop is
where the setup has failed. The target is where you take what you came for.
Both are set BEFORE the entry, written down and handed on. A stop is a plan,
not a guarantee: a gap or a fast market can fill past it.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan                           # entry.json: midpoint stop, 2R target
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop or-mid --target 1R --write
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop atr:1.5            # needs the session's bars
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol RELIANCE --entry 1284.10 --or-high 1283.90 --or-low 1269.00 --entry-time 09:40
python3 "${CLAUDE_SKILL_DIR}/exit.py" show                           # the current trader-india/plan.json
```

Other flags: `--flat-by 15:10`, `--json`, `--now "2026-12-11 09:41"` (IST),
`--entry PRICE` with a waiting entry.json to plan ahead, `--contract`,
`--offline FILE` (saved bars, for an ATR stop).

## What it reads and writes

| file | what |
| --- | --- |
| `trader-india/entry.json` | the trigger from india-entry: symbol, contract, entry price, time, bar, opening range, tick, lot value |
| `trader-india/config.json` | `nse.flat_by` (15:10), MCX `flat_by_minutes_before_close` (30), `min_reward_risk` (1.0, enforced by india-risk) |
| Upstox candles | only for an `atr:K` stop: the session's bars up to the entry bar |
| `trader-india/plan.json` | with `--write`: entry, stop and its rule, target and its R, risk a share (or per unit and per lot), reward:risk, flat by |

## Stops and targets

| stop | where it goes |
| --- | --- |
| `or-mid` | the opening-range midpoint (the default for an opening-range breakout) |
| `or-low` | the opening-range low: wider, so fewer shares or lots for the same max loss |
| `price:X` | your price |
| `pct:X` | X percent under the entry |
| `atr:K` | K times the 14-bar ATR under the entry, on the session's bars up to the entry bar (fewer bars: it averages all and says so) |

- **Rounding.** To the instrument's tick (from Upstox's instrument file: NSE
  stocks ₹0.01 to ₹0.10 by price band, crude ₹1, natural gas ₹0.10, gold ₹1).
  The stop rounds DOWN, away from the entry. Target = entry + R x risk, half up.
- **Refused, with the reason.** A stop at or above the entry. A target at or
  below it. A risk under 0.05% of the price or 2 ticks: too tight. An entry
  that has not triggered (unless `--entry`). A short.
- **Flat by.** NSE 15:10 IST (before brokers' MIS auto square-off around
  15:20). MCX 30 minutes before its close: 23:00 in US summer, 23:25 in US
  winter. Out by then, win or lose, no overnight hold. An entry at or after
  the flat-by time is refused.
- **MCX.** Risk is shown per price unit and per lot (crude: ₹100 a lot per
  ₹1; gold mini: ₹10 a lot per ₹1, quoted per 10 g).

## Steps

1. Run it right after `/india-entry` triggers. Before that, `--entry PRICE`
   plans ahead.
2. Use the default stop for an opening-range breakout unless the user names
   another. A level setup needs one: ask.
3. Run `exit.py plan --write`. Read back the entry, the stop and its rule,
   the target and its rule, the risk, reward:risk and flat by.
4. If it refuses, say the reason and the fix. Never loosen anything yourself.
5. Say once that the stop is a plan, not a guarantee.
6. Hand off to `/india-timemachine`, then `/india-budget`. Offer `/india-alerts`.

## Example

RELIANCE, 2026-12-11. Entry 1,284.10 at 09:40 IST, range 1,269.00 to 1,283.90:

```
Exit plan: RELIANCE long, 2026-12-11, opening-range breakout on 5-minute bars
  Entry         1,284.10 at 09:40 IST (bar 5)
  Stop          1,276.40  opening-range midpoint: (1,283.90 + 1,269.00) / 2 = 1276.45, rounded down to the tick
  Target        1,299.50  2R (2 times the risk)
  Risk          7.70 a share (0.60% of the entry)
  Reward:risk   2.0
  Flat by       15:10 IST, win or lose: no overnight hold (MIS)
```

## Rules

- The stop and the target are set before the entry, never after.
- Never move a stop further from the entry once the trade is on.
- Plain numbers only. It never prints a P&L or a return.
- Long side only.

## What it never does

It never places an order, never sizes a position, never widens a stop to
make a plan pass, and never calls a stop a guarantee.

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
