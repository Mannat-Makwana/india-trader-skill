---
name: india-broker
description: >-
  Order Executor for NSE stocks, NSE and MCX options and MCX futures via Zerodha Kite.
  Paper trading by default (a simulated fill, no broker call), never without
  your yes. Shows each order as a plain ticket (the MIS entry, the stop-loss
  order that follows it, the max loss at the stop with charges) plus the
  exact JSON for Kite's place_order, records your yes word for word, then
  Claude's own Allow once / Deny card asks again for each call. Builds the
  sell ticket that closes an intraday position by your flat-by time,
  records fills, and logs each trade's max loss so india-risk can hold the
  daily limit. Covers setting up Zerodha's Kite MCP server (the hosted one is
  read-only; orders need the self-hosted server with your own Kite Connect
  keys, kept out of the chat) and setting order tools to "Needs approval".
  Use when the user says "place the order", "buy it", "execute", "send it to
  Kite", "close my position", "square off", "flatten", "get me out",
  "connect Kite", "paper trade it", or after /india-risk passes.
argument-hint: "[order number]"
---

# india-broker

The Order Executor is the only skill in this pack that can lead to a real
order, so it is the strictest. An order reaches the market only after three
separate gates, every time:

1. **india-risk passed this exact order today** (matched by fingerprint).
2. **The user typed an explicit yes for this one ticket** in the chat.
3. **The user clicked Allow once** on Claude's own permission card, for each
   `place_order` call, because the Kite order tools are set to "Needs approval".

Kite has no bracket orders, so one ticket is two calls: the entry, then
(after it fills) its stop-loss order. The one yes covers that ticket's two
calls; each call still shows Claude's card. The target is not a broker
order: india-alerts watches it, and getting out is a new ticket.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show                      # every ticket, READY or not
python3 "${CLAUDE_SKILL_DIR}/ticket.py" approve --index 1 --reply "yes"
python3 "${CLAUDE_SKILL_DIR}/ticket.py" flatten --symbol RELIANCE26DEC1280CE --price 41.50   # an option: a LIMIT 5% under its last price
python3 "${CLAUDE_SKILL_DIR}/ticket.py" paper --index 1           # PAPER: a simulated fill at the plan's entry
python3 "${CLAUDE_SKILL_DIR}/ticket.py" result --index 1 --leg entry --status placed --broker-id ID --filled-qty 55 --filled-price 1284.20
python3 "${CLAUDE_SKILL_DIR}/ticket.py" result --index 1 --leg stop --status placed --broker-id ID
python3 "${CLAUDE_SKILL_DIR}/ticket.py" fill --symbol RELIANCE --side sell --qty 55 --price 1299.50
python3 "${CLAUDE_SKILL_DIR}/ticket.py" flatten --symbol RELIANCE --qty 55
python3 "${CLAUDE_SKILL_DIR}/ticket.py" log
```

`ticket.py` never talks to a broker. It renders tickets, checks that a reply
is a real yes for that order, records paper fills, builds the flatten ticket
and keeps the log in `trader-india/state/broker.json`. `--now` pins the clock (IST).

## What it reads and writes

| file | what |
| --- | --- |
| `trader-india/orders.json` | the proposed orders (india-budget writes it; `flatten` replaces it) |
| `trader-india/state/risk.json` | india-risk's verdicts; only today's PASS is READY |
| `trader-india/state/broker.json` | every yes, not-a-yes, paper fill, placed, denied, failed and fill, with each entry's max loss |
| `trader-india/portfolio.json` | the paper ledger: cash and positions (MCX holds the estimated margin) |

## Paper trading (the default)

With `"paper": true` nothing goes to a broker. After the user's yes,
`ticket.py paper --index N` records a fill at the plan's entry (or
`--price`), and `fill` records the exit when the stop, the target or the
flat-by time comes. Use this until the user has watched the whole flow work.

## Live: Zerodha Kite MCP

Zerodha publishes an MCP server: github.com/zerodha/kite-mcp-server.

- **Hosted, read-only**: `https://mcp.kite.trade/mcp`. No API key; the user
  logs in to Kite in their browser through its `login` tool. Its README says
  the hosted version leaves out the trading operations, so it gives quotes,
  holdings, positions and orders, but cannot place one. In Claude Code:
  `claude mcp add --transport http kite https://mcp.kite.trade/mcp`. In
  Claude Desktop or claude.ai: add it as a custom connector.
- **Self-hosted, can place orders**: the user builds the server (Go 1.21+),
  creates a Kite Connect app at developers.kite.trade for an API key and
  secret, and registers it themselves in their own terminal, for example
  `claude mcp add kite --env APP_MODE=stdio --env KITE_API_KEY=... --env
  KITE_API_SECRET=... -- /full/path/to/kite-mcp-server`. Never ask for,
  read, store or repeat the key or secret. Its tools include `place_order`,
  `modify_order`, `cancel_order`, `get_orders`, `get_positions`,
  `get_margins`, `search_instruments` and the GTT tools.
- **Needs approval.** Claude Code: in `.claude/settings.json`,
  `"permissions": {"ask": ["mcp__kite__place_order", "mcp__kite__modify_order",
  "mcp__kite__cancel_order", "mcp__kite__place_gtt_order",
  "mcp__kite__modify_gtt_order", "mcp__kite__delete_gtt_order"]}`. Claude
  Desktop: Customize > Connectors > the Kite server > each order tool:
  Needs approval. Never "Always allow".
- **Check before the first call each session**: look at the `place_order`
  tool's input schema. The ticket uses Kite Connect's order fields
  (`variety`, `exchange`, `tradingsymbol`, `transaction_type`, `quantity`,
  `product`, `order_type`, `price`, `trigger_price`, `validity`). If the
  schema names them differently, stop and tell the user; never improvise.
- **MCX**: confirm the contract with `search_instruments` (the ticket's
  `tradingsymbol` is built as CRUDEOIL + 27 + JAN + FUT), and confirm how
  that tool's `quantity` counts for MCX (this pack sizes in lots). If either
  does not match, stop.

Set `"paper": false` only when the user does it themselves.

## Steps: the entry

1. `ticket.py show`. Only READY tickets go to the user. NOT READY or BLOCKED
   goes back to `/india-risk`.
2. Show ONE ticket and ask: "Place this order? Reply yes or no." One ticket
   per question. Never offer "yes to all".
3. Run `ticket.py approve --index N --reply "<the user's reply, word for word>"`.
   If it prints "Not recorded" (a "sure", "ok", "yes to all", "yes, but wait",
   or a yes that names another stock or quantity), ask again. Never turn a
   reply into a yes yourself. "haan" counts as yes.
4. PAPER: `ticket.py paper --index N`. LIVE: only after "Recorded your yes",
   call `place_order` with exactly the `kite` JSON the ticket printed;
   Claude's card appears: Allow once or Deny.
5. Record it: `ticket.py result --index N --leg entry --status placed
   --broker-id <order_id> --filled-qty Q --filled-price P` (from
   `get_order_history` / `get_positions`), or `--status denied`, or `failed`
   with `--note`. A failed order is not retried without a new check and yes.
6. LIVE: once the entry has filled, call `place_order` with exactly the
   `kite_stop` JSON (its own card), then `result --leg stop`.

## Steps: while it is open, and out by flat-by

- india-alerts watches the stop, the target and the flat-by time.
- When the stop-loss fills: `ticket.py fill --symbol S --side sell --qty Q --price P`.
- At the target, or by `flat_by` (NSE 15:10 IST, before MIS auto square-off;
  MCX 30 minutes before its close), get out:
  1. `get_positions` (read only) for the quantity.
  2. `ticket.py flatten --symbol S --qty Q` writes a MARKET sell.
  3. `/india-risk`: a sell that only closes what you hold is never blocked by day limits.
  4. `ticket.py show`, then the user's yes for that one ticket.
  5. LIVE: first `cancel_order` the open stop-loss order (from `get_orders`;
     Needs approval), or it could sell the same shares again. Then
     `place_order` with the ticket, then `result`. PAPER: `ticket.py fill`.

## Example (paper)

```
ORDER 1 of 1, PAPER (simulated: no broker call)
  BUY 55 shares RELIANCE (NSE), MARKET, MIS, good for today
  then, once it fills: stop-loss SL SELL 55, trigger 1,276.40, limit 1,270.00
  target 1,299.50: watched by /india-alerts (Kite has no bracket orders; you exit with a new ticket)
  max loss about ₹423.50 if the stop fills at 1,276.40, plus about ₹72.14 charges (it can fill worse in a fast market)
  READY: india-risk PASS at 09:41, waiting for your yes
```

The user replies "yes". `approve` records it, `paper` records the fill at
1,284.10. At 10:50 the 1-minute low trades through 1,276.40: india-alerts
rings STOP and `fill` records the exit.

## What it never does

- Never places an order without all three gates, and never two tickets on one yes.
- Never places orders from a scheduled or background task: nobody is there to say yes.
- Never asks for, reads, stores or repeats API keys, secrets, passwords or the Kite login.
- Never switches `"paper"` to false. The user does that themselves.
- Never calls order tools for options, never modifies or cancels anything except the stop-loss order of
  a position the user is exiting, and only with its own card.
- Never promises a fill price: a market order and a stop fill at whatever the market gives.

## Options (NFO)

- The ticket shows the lots and the shares: Kite's `quantity` for an option
  is in SHARES (2 lots of RELIANCE = 1000). For MCX it is in lots.
- Exchange `NFO`, the Zerodha symbol (`RELIANCE26DEC1280CE`, weekly
  `NIFTY26D2225700CE`). Confirm it with Kite's `search_instruments` first.
- The entry is a LIMIT order; the stop is SL (trigger plus a limit 5% under
  it). Getting out is a LIMIT sell (`flatten --price LAST`), never MARKET.
- Record a fill with `--filled-qty` as Kite reports it (shares); the tool
  turns it into lots and refuses a part lot.
- Options pass india-risk only with `"allow_options": true` in the user's
  own config, and are only ever bought.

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
