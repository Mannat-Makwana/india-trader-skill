---
name: india-budget
description: >-
  Budget Manager for NSE stocks, NSE and MCX options and MCX futures. Sizes every
  position to your capital and your max loss per trade, in rupees. Reads the
  plan from india-exit (entry, stop, target), finds the whole shares (NSE)
  or whole lots (MCX, options: the premium paid in full) that fit inside four limits (max loss per trade including
  Zerodha's estimated charges, position cap, max order, cash or estimated
  MCX margin), says which limit decided it, and writes ONE proposed order
  (an MIS entry plus its stop-loss order, in Zerodha Kite's order format) to
  trader-india/orders.json. A stop too far away for your max loss is a plain
  refusal, not a smaller order. Nothing is placed. Use when the user says
  "how many shares", "how many lots", "size this trade", "how much should I
  buy", "I have 1 lakh", "I only want to risk 500 a trade", "set my rules",
  or after /india-exit writes a plan.
argument-hint: "[--limit [PRICE]] [--write]"
---

# india-budget

The Budget Manager turns a plan ("buy RELIANCE at 1,284.10, stop 1,276.40")
into an exact order ("buy 55 shares"), inside rules the user sets once. The
stop decides the size: the further away the stop, the fewer shares or lots.
It writes a proposal only. india-risk checks it and india-broker asks the
user yes or no. Sizing to a max loss keeps each loss small; it does not make
a trade win.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py"                    # trader-india/plan.json + config
python3 "${CLAUDE_SKILL_DIR}/size.py" --write            # write trader-india/orders.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --limit --write    # a LIMIT order at the plan's entry
python3 "${CLAUDE_SKILL_DIR}/size.py" --limit 1284.50    # a LIMIT order at 1,284.50
```

`--now "2026-12-11 09:41"` pins the clock (IST). A plan for another day is refused.

## Options

An option is sized in whole lots (RELIANCE 500 shares, NIFTY 65). One lot
costs premium x lot size, paid in full: no leverage. The loss at the stop is
(entry - stop) x lot size plus Zerodha's option charges (₹20 an order, STT
0.15% of the sell premium, exchange 0.03553%, stamp, SEBI, GST). The order
is a LIMIT at the premium plus `options.limit_buffer_pct` (1%), rounded up
to the tick: Zerodha blocks market orders on stock options. The stop-loss
is SL (a trigger and a limit 5% under it): NSE takes no SL-M on options.
Kite's quantity for an option is in SHARES (lots x lot size); the order
file shows both. A ₹500 max loss rarely fits one lot of a stock option: say
so plainly, never raise the limit for the user.

## What it reads and writes

| file | what |
| --- | --- |
| `trader-india/config.json` | the rules (start from `config.example.json` in this folder) |
| `trader-india/plan.json` | the trade from india-exit |
| `trader-india/prices.json` | optional: a fresh (under 15 minutes) price above the plan's entry means a bigger risk (india-alerts writes it) |
| `trader-india/portfolio.json` | optional: its cash caps the size (india-broker keeps it) |
| `trader-india/orders.json` | the one proposed order it writes with `--write` |

## Step 1: set the rules once

If `trader-india/config.json` does not exist, copy `config.example.json` into
`trader-india/config.json` and ask the user for each value in plain words:

- **capital_inr**: how much money this is for. Only money they can afford to lose.
- **cash_buffer_pct**: how much always stays unused (default 10).
- **max_loss_per_trade_inr**: the most one trade may lose at the stop, charges included (default ₹500).
- **max_position_pct**, **max_order_inr**, **min_order_inr**: the biggest position (75% of capital),
  the biggest order (₹80,000; for MCX this caps the estimated margin) and the smallest (₹500).
- Day limits india-risk enforces: **max_daily_loss_inr** (₹1,500), **max_trades_per_day** (3),
  **min_reward_risk** (1.0), **require_stop** (true). **more_trades_only_after_profit** (false):
  past the trade count, another trade only on the day's profit, risking at most
  **risk_share_of_profit_pct** (50) of it. Closing sells record the day's result, net of charges.
- **nse**: `no_entries_before` 09:30, `no_entries_after` 14:45, `flat_by` 15:10 (IST).
  **mcx**: entries from 15 minutes after the open to 60 minutes before the close, flat 30 minutes
  before the close, `rollover_days` 3, `margin_pct_estimate` 15.
- **charges**: Zerodha's published rates (zerodha.com/charges, read 2026-12-16). Change them for
  another broker. **include_charges** true counts them inside the max loss.
- **blocked**: symbols they never want to trade.
- **display_tz**: show times in their own zone too, an IANA name like `Africa/Nairobi` (EAT) or
  `Asia/Dubai`; empty means India time only. **notify**: desktop notifications on triggers and alerts.
- **allow_options** (false) and **options**: whether NSE options may be bought at all, and how:
  `expiry` near, `min_days_to_expiry` 2, `strike` atm, `no_expiry_day_entries`, `min_premium_inr` 2,
  `min_oi_lots` 50, `order_type` LIMIT with `limit_buffer_pct` 1, `stop_limit_buffer_pct` 5,
  `risk_free_pct` 6. Ask before turning options on; never turn them on for the user.
- Keep **paper** true until they have watched it work.
- **holidays**: add the 2027 NSE and MCX holiday lists when the exchanges publish them.

## Step 2: size the trade

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py" --write
```

NSE: whole shares, full value (no MIS leverage unless `allow_margin`). MCX:
whole lots; a lot's value per ₹1 move comes from Upstox's instrument file
(crude ₹100, crude mini ₹10, gold ₹100 per ₹1 on the 10 g quote, gold mini
₹10, silver mini ₹5 per ₹1 a kg, natural gas ₹1,250). The size is the
smallest of:

| limit | NSE shares / MCX lots |
| --- | --- |
| max loss | largest q with q x risk x lot value + charges of the round trip <= `max_loss_per_trade_inr` |
| position cap | capital x `max_position_pct` / value (MCX: / estimated margin) |
| max order | `max_order_inr` / value (MCX: / estimated margin) |
| cash / margin | (capital minus the buffer, or the portfolio's cash) / value (MCX: / estimated margin) |

The MCX margin is an ESTIMATE (`margin_pct_estimate`, 15% of the contract
value). The real SPAN + exposure margin changes daily: say so, and point to
Kite's margin calculator.

The entry it sizes at: the limit price with `--limit`; otherwise the plan's
entry, or a fresh higher price from `trader-india/prices.json`. A lower
price never shrinks the risk.

It refuses, and writes no order, when: zero shares or lots fit, the order is
under the minimum, reward:risk is under `min_reward_risk`, the stop is not
below the entry, the target is not above it, the plan is for another day, the
symbol is blocked, or the plan is a short. Say the reason in one line.

## Step 3: show the user

Show the four limits, which one decided, the shares or lots, the value (and
estimated margin), the loss at the stop and the charges. Say plainly that a
stop is an order, not a promise. Then hand over to `/india-risk`.

## Example

RELIANCE on 2026-12-11: entry 1,284.10, stop 1,276.40, target 1,299.50 (2R),
the example config (₹1,00,000 capital, ₹500 max loss):

```
  limit          shares
  max loss       55   <- decides it
  position cap   58
  max order      62
  cash           70
55 shares = ₹70,625.50. Loss at the stop ₹423.50, plus about ₹72.14 charges (brokerage ₹40.00, STT ₹17.55, GST ₹8.00, other ₹6.58) = ₹495.64.
Proposed (not placed): BUY 55 shares RELIANCE, MARKET, MIS; then a stop-loss SL sell, trigger 1,276.40, limit 1,270.00.
```

On crude oil the same ₹500 max loss refuses a full CRUDEOIL lot (₹1,600 at
a 16-point stop) and sizes 2 lots of CRUDEOILM instead. The order written:

```json
{"symbol": "RELIANCE", "segment": "NSE", "side": "buy", "qty": 55, "order_type": "MARKET", "product": "MIS",
 "stop": 1276.4, "target": 1299.5,
 "kite": {"variety": "regular", "exchange": "NSE", "tradingsymbol": "RELIANCE", "transaction_type": "BUY",
          "quantity": 55, "product": "MIS", "order_type": "MARKET", "validity": "DAY"},
 "kite_stop": {"variety": "regular", "exchange": "NSE", "tradingsymbol": "RELIANCE", "transaction_type": "SELL",
               "quantity": 55, "product": "MIS", "order_type": "SL", "trigger_price": 1276.4, "price": 1270.0,
               "validity": "DAY"},
 "why": "...", "plan": {"...": "notes for india-risk and india-broker, never sent"}}
```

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
