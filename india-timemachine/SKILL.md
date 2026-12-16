---
name: india-timemachine
description: >-
  Time Machine for NSE stocks, NSE and MCX options and MCX futures. Replays every possible outcome
  of a trade before you risk a rupee: 10,000 simulated sessions plus every
  past time the setup fired. Takes the plan from india-exit (entry, stop,
  target), rebuilds the rest of the day 10,000 times from the instrument's
  own 5-minute bars over the last 60 days (Upstox), and re-runs the same rule
  on every real past session. Prints the odds of target first, stop first,
  or neither by the flat-by time, where the price sits then, the average R,
  the history, and one honest verdict, then hands off to /india-budget. An
  option is replayed through its stock or index and repriced every bar. Use
  when the user says "run the time machine", "replay this trade", "what are
  the odds", "simulate this trade", "monte carlo", "backtest this setup",
  "how often does this hit the target", "is this a coin flip", or after
  /india-exit writes a plan, before /india-budget.
argument-hint: "[run | chart] [--until HH:MM] [--seed N]"
---

# india-timemachine

The Time Machine sits between the plan and the money. Before anything is
sized or sent, it asks: if today plays out like the instrument's own last 60
days, how often does this plan hit the target first, the stop first, or
neither? It answers with 10,000 replays and with the real record of the same
rule on every past session. It is a simulation, not a prediction.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run                 # trader-india/plan.json, 10,000 replays, seed 19
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --write         # also save trader-india/timemachine.json
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --until 15:25   # end each replay at another time
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --json
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --symbol RELIANCE --date 2026-12-11 \
    --entry 1284.10 --stop 1276.40 --target 1299.50 --entry-time 09:40 --or-minutes 15
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" chart               # ASCII fan chart of the saved run
```

Other flags: `--replays N`, `--seed N` (default 19), `--window N` (default 2
bars), `--offline FILE` (saved bars), `--now` (IST).

## Options

For an option plan the replays move the stock or index that triggered it
(its own 60 days of bars) and reprice the option with Black-Scholes (Black-76 for an MCX option, which is
on a future) at
every bar: the entry's implied volatility held fixed, the time to expiry
shrinking bar by bar. So time decay is in it; a change in volatility is
not. The premium stop and target become underlying levels that drift a
little each bar. The history line is the same rule on the stock itself, in
its own R. Say both limits when you read the result back.

## What it reads and writes

| file | what |
| --- | --- |
| `trader-india/plan.json` | the plan from india-exit |
| Upstox candle API | 60 calendar days of 5-minute bars (3 requests, about a month each), public, no login |
| `trader-india/timemachine.json` | with `--write`: plan, odds, percentiles, fan-chart bands, 160 sample paths, a histogram, the history and the verdict |

## How it works

1. **The pool.** Only FULL normal sessions before the plan's date: every
   5-minute bar from the open to the close (NSE 75 bars, 9:15 to 15:30; MCX
   174 or 179, 9:00 to 23:30 or 23:55). Evening-only days, holidays and
   today are left out. Each bar becomes four ratios to the bar before.
2. **One replay.** From the entry price, for each bar left until `--until`
   (default: the plan's flat-by time), draw a past bar from the same time of
   day (plus or minus 2 bars) and scale it. Stop first, then target. A bar
   that touches both counts as the stop. A gap through the stop still
   counts as -1R here; a real fill can be worse.
3. **10,000 replays** give target first, stop first, neither (still open at
   `--until`) and green (target first or above the entry then), the price
   percentiles and the average R.
4. **The history.** The plan's own rule (the same opening range, entry
   window, stop rule and target R) on every one of those real sessions.
5. **The verdict.** Among replays that hit a side, how often the target came
   first, against break-even 1 in (1 + R): 50% at 1R, 33% at 2R. Under 5
   points away: "Close to a coin flip" (1R) or "Close to break-even". 5 to 15:
   "Leans toward". 15+: "Strongly toward". A line follows when more than 40%
   hit neither, and when the average R points the other way.

**The seed.** `random.Random(seed)`, 19 by default: same plan, data and seed,
same numbers. Say the seed with every result.

It refuses when there are fewer than 20 full sessions (a thin MCX contract
can have gaps), when the entry bar is not in the data, or when the plan has
no entry time.

## Steps

1. Make sure `trader-india/plan.json` is today's plan from `/india-exit`.
2. Run `timemachine.py run --write`.
3. Tell the user, in this order: the four odds, the median and 5 to 95 range
   of the price at the end, the average R, the history, then the verdict and
   any line under it exactly as printed. Say the seed.
4. If it is a coin flip or close to break-even, say so plainly. If the
   history and the replays disagree, say that too.
5. Say once that this is built from the last 60 days and is not a prediction:
   results, RBI policy, OPEC, US data at 19:00 IST and halts can do things
   those 60 days never did. Check `/india-news` first.
6. If the user still wants the trade, hand off to `/india-budget`.

## Example

RELIANCE, 2026-12-11: entry 1,284.10 at 09:40, stop 1,276.40, target
1,299.50 (2R), on the repo's saved bars:

```
10,000 replays of the rest of the session, 09:40 to 15:10 IST (66 five-minute bars), seed 19.
  target first    22.6 %
  stop first      63.3 %
  neither         14.1 %   still open at 15:10
  green           34.1 %   target first, or above the entry at 15:10
History: the same rule on each of those 37 real sessions fired 22 times:
4 target, 11 stop, 7 neither. Average R -0.052.
Leans toward the stop: target first 22.6 % vs stop first 63.3 % (at 2R the target needs 33 % of the replays that hit a side; it got 26 %).
```

That day the stop was hit at 10:50. The replay said the odds leaned that way.

## Rules

- Every number comes from the run. Never round a coin flip up into an edge.
- Repeat the verdict lines as printed; never judge a 2R plan by target vs stop alone.
- Simulated odds are not predictions and not promises. Say it once.
- Always say the seed. One plan per run.

## What it never does

It never places an order, never sizes a position, never changes the plan,
never calls a result a sure thing, and never uses a bar that has not closed
or mixes today's bars into the pool.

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
