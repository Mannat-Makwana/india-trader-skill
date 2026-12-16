---
name: india-risk
description: >-
  Risk Manager for NSE stocks, NSE and MCX options and MCX futures. Checks every
  proposed order against your limits and stops anything over them before it
  can reach the broker. An entry needs a stop; the loss at the stop plus
  charges must fit your max loss per trade; reward:risk must meet your
  minimum; the day's risk must fit your daily loss limit and trade count;
  no new entries outside the entry window or when the market is closed.
  Also: blocked symbols, order size, position cap, cash or MCX margin, short
  sales, malformed Kite orders, duplicates. Options pass only with
  allow_options, only bought (writing is always blocked), never on expiry
  day, with a LIMIT entry and an SL stop. Getting out is never blocked by a
  day limit. Prints PASS or BLOCK with the reason. Use when the user says
  "check my order", "is this safe", "risk check", "can I take this trade",
  "how much have I risked today", or before /india-broker, always.
argument-hint: "[--no-write] [--json]"
---

# india-risk

The Risk Manager is the gate between a proposal and the broker. Every order
written by india-budget or india-broker's flatten passes through it. A BLOCK
is final for that order: it does not go to the user for a yes, and it does
not go to the broker. These limits keep each loss and each day's losses
small. They do not make a trade win.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/check.py"                           # writes trader-india/state/risk.json
python3 "${CLAUDE_SKILL_DIR}/check.py" --json
python3 "${CLAUDE_SKILL_DIR}/check.py" --no-write                # look without recording
python3 "${CLAUDE_SKILL_DIR}/check.py" --now "2026-12-11 09:41"  # pin the clock (IST)
```

## Options (segment NFO)

| rule | what it does |
| --- | --- |
| `allow_options` | false by default: every option order is BLOCKED until the user sets it true in their own config |
| writing | selling an option you do not hold is writing it: always BLOCKED, whatever the config |
| expiry day | no new option on its expiry day (`options.no_expiry_day_entries`) |
| premium | under `options.min_premium_inr` (₹2): BLOCKED, far out-of-the-money options rarely pay |
| order types | the entry must be LIMIT (Zerodha blocks MARKET on stock options); the stop SL, never SL-M |
| liquidity | no trade today: BLOCKED; open interest under `options.min_oi_lots` (50): a warning |
| cash | the whole premium (lots x lot size x premium) |
| quantity | Kite's quantity must be lots x lot size (shares) |

## What it reads and writes

| file | what |
| --- | --- |
| `trader-india/orders.json` | the proposed orders (india-budget, or india-broker's flatten) |
| `trader-india/config.json` | the limits (india-budget ships `config.example.json`) |
| `trader-india/portfolio.json` | cash and positions; if missing, a fresh account funded with `capital_inr` |
| `trader-india/prices.json` | a fresh price raises the entry it measures risk from |
| `trader-india/state/broker.json` | what was placed today: duplicates, trades, daily loss, order count |
| `trader-india/state/risk.json` | the verdicts it writes, with a fingerprint of each exact order |

## Entries and exits

An **entry** opens or adds to a position: a buy, or a sell that would go
short. An **exit** only reduces what you hold. Getting out must always be
possible, so an exit is checked for format, asset and short sales only;
every other rule becomes a warning for it, never a BLOCK.

## The checks

Orders are checked in file order, as if each passed order had filled.

| check | blocks when |
| --- | --- |
| format | no symbol; side not buy/sell; quantity not a whole number above 0; type not MARKET/LIMIT; LIMIT without a price; the `kite` order does not match (side, quantity, type); product not MIS/NRML/CNC (CNC is not for MCX); the stop-loss order is not a SELL of the same quantity, not SL/SL-M, or an SL without a limit at or under its trigger |
| asset | not an NSE stock or a supported non-agri MCX future; an option while `allow_options` is false |
| short | a sell of more than you hold (`allow_short` false) |
| blocked | (entries) the symbol is on the `blocked` list |
| size | (entries) under `min_order_inr` (NSE) or over `max_order_inr` (MCX: the estimated margin) |
| position | (entries) the position would be over `max_position_pct` of capital |
| cash | (entries) it would leave less than the cash buffer, or need margin you have not allowed |
| stop | (entries) no stop while `require_stop` is true; a stop on the wrong side |
| loss | (entries) qty x risk x lot value + estimated charges over `max_loss_per_trade_inr` |
| reward:risk | (entries) under `min_reward_risk` |
| daily loss | (entries) the max losses of today's entries plus this one over `max_daily_loss_inr` |
| trades | (entries) `max_trades_per_day` entries already placed today. With `more_trades_only_after_profit`: another entry only once every trade is closed, the day is in profit net of charges, and it risks at most `risk_share_of_profit_pct` (50) of that profit, so the day stays positive (it then skips the daily loss check) |
| window | (entries) outside the segment's entry window (NSE 09:30 to 14:45; MCX 15 minutes after the open to 60 before the close), or the market is closed today |
| duplicate | (entries) the same symbol and side twice in one batch, or already placed today |
| daily limit | (entries) `max_orders_per_day` orders already placed today |
| stale | (entries) the order's plan is for another day |

- **The entry it measures from**: the limit price for a LIMIT order; for a
  MARKET order, the HIGHER of the plan's entry and a fresh (under 15
  minutes) price from `trader-india/prices.json`.
- **Daily loss** counts the full max loss (with charges) of every entry
  placed today, win or lose, as india-broker logged it.
- **The window** is IST, worked out in the tool, never from the computer's
  time zone. Weekends, NSE holidays and MCX holidays are closed; on an
  NSE-only holiday MCX trades the evening session only.

Warnings do not block, but say them: a LIVE account, a stop that lives only
in the plan, a price too old to use, MCX's evening-only session, a year
whose holiday list is not loaded.

## Steps

1. If the price may have moved since the plan, refresh it first
   (`alerts.py quote SYMBOL --write`).
2. Run `check.py`. Exit 0 means every order passed, 1 means one was blocked.
3. Tell the user order by order: the max loss at the stop with charges,
   reward:risk, and how much of today's limits it uses. For a BLOCK, give the
   reason and the fix. Never change a limit yourself.
4. If the order changes in any way, run the check again. india-broker
   matches each order to its verdict by fingerprint.

## Example

The RELIANCE order from india-budget at 09:41 IST on 2026-12-11, fresh ₹1,00,000 paper account:

```
PASS  #1 buy RELIANCE 55 shares, entry
          entry 1,284.10 (the plan's entry), stop 1,276.40, target 1,299.50
          max loss ₹423.50 at the stop + ₹72.14 charges = ₹495.64 (limit ₹500), reward:risk 2.0 (min 1.0)

1 passed, 0 blocked at 2026-12-11 09:41 IST. Today after the passed orders: 1 of 3 trades, ₹495.64 of ₹1,500 daily loss. Cash after: ₹29,374.50 (paper account).
```

At 09:25 the same order is blocked by the window (no new NSE entries before 09:30).

## What it never does

It never places an order, never edits an order to make it pass, never
loosens a limit, never blocks a sell that only gets the user out, and never
treats a PASS as the user's yes.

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
