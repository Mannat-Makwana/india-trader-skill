---
name: india-options
description: >-
  Options Desk for NSE stock and index options (RELIANCE, HDFCBANK, NIFTY,
  BANKNIFTY, FINNIFTY, ...) and MCX commodity options (CRUDEOIL, CRUDEOILM,
  GOLDM, SILVERM, ...). Lists the coming expiries and lot sizes, shows
  the option chain around the price (premium, implied volatility, delta,
  open interest for calls and puts), picks the contract an entry would buy
  (at the money by default, the near expiry) and explains it: the cost of a
  lot, intrinsic and time value, the Greeks, time decay a day, break-even at
  expiry, Zerodha's charges and what the premium does if the stock moves.
  Free Upstox data, no login. Reads only: buying is /india-entry --option,
  then the usual exit, budget, risk and broker steps. This pack only BUYS
  options, never writes them. Use when the user says "option chain", "which
  strike", "call or put", "CE", "PE", "NIFTY options", "weekly expiry",
  "lot size", "Greeks", "theta", "implied volatility", "is this option
  liquid", "crude options", "gold mini call", or "what does RELIANCE 1280 CE
  cost".
---

# india-options

The Options Desk explains an NSE or MCX option before anyone buys one. It reads
the contract list and the last trades, then works out what the premium is
made of and how it moves. It never buys, sells or sizes anything.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/opt.py" expiries RELIANCE                # coming expiries, lot size, days left
python3 "${CLAUDE_SKILL_DIR}/opt.py" chain RELIANCE                   # 5 strikes each side: CE and PE
python3 "${CLAUDE_SKILL_DIR}/opt.py" chain NIFTY --expiry next --strikes 3
python3 "${CLAUDE_SKILL_DIR}/opt.py" pick RELIANCE --type CE          # the contract an entry would buy
python3 "${CLAUDE_SKILL_DIR}/opt.py" pick NIFTY --type PE --strike otm1 --at-spot 25500,25800
python3 "${CLAUDE_SKILL_DIR}/opt.py" greeks RELIANCE26DEC1280CE       # an option you name
python3 "${CLAUDE_SKILL_DIR}/opt.py" greeks "NIFTY 25700 CE" --premium 120 --spot 25650
python3 "${CLAUDE_SKILL_DIR}/opt.py" chain CRUDEOILM                  # MCX: options on the crude mini future
python3 "${CLAUDE_SKILL_DIR}/opt.py" pick GOLDM --type CE
python3 "${CLAUDE_SKILL_DIR}/opt.py" greeks "CRUDEOILM 7250 CE"
```

Names: Zerodha's symbols (`RELIANCE26DEC1280CE` monthly, `NIFTY26D2225700CE`
weekly: year, month code 1-9/O/N/D, day), or plain `RELIANCE 1280 CE`
(the near expiry). Index names: `NIFTY`, `BANKNIFTY`, `FINNIFTY`,
`MIDCPNIFTY`, `NIFTYNXT50`. Other flags: `--expiry near|next|YYYY-MM-DD`,
`--strike atm|itm1|otm1|...|PRICE`, `--spot X`, `--premium X`, `--now`,
`--offline FILE` (the underlying's bars), `--option-offline FOLDER`.

## MCX options

Commodity options (`CRUDEOILM27JAN7250CE`, `GOLDM26DEC132000CE`, or
`CRUDEOILM 7250 CE`) differ from NSE ones. Say these when they matter:

- **They are options on a future.** Each expiry is written on one month's
  futures contract (crude's January options on the 19 Jan future; gold
  mini's December options on the 5 Jan future). The desk prices them on
  that future, with **Black-76**, and names it.
- **The lot.** CRUDEOILM 10 bbl (₹10 a lot per ₹1 of premium), CRUDEOIL
  100 bbl (₹100), GOLDM 100 g quoted per 10 g (₹10), SILVERM 5 kg (₹5).
  Kite's quantity counts **lots**, not units.
- **Monthly only,** expiring in the evening, a few days before the future.
- **Held into expiry it turns into the futures position** (devolvement),
  with full futures margin. This pack is intraday: flat by 30 minutes
  before MCX's close.
- **Charges:** ₹20 an order, CTT 0.05% of the sell premium, MCX's
  transaction charge, stamp, SEBI, GST.
- **Liquidity:** MCX counts open interest and volume in lots. Many strikes
  trade a few lots a day: check the bid and ask in Kite.

## What it reads

| source | what |
| --- | --- |
| Upstox NSE instrument file (public) | every listed option: strike, expiry, lot size, tick, weekly or monthly |
| Upstox candles (public) | the underlying's last completed bar, each option's last trade and its open interest |
| `trader-india/config.json` | `options`: expiry, strike, `min_days_to_expiry` (2), `min_premium_inr`, `min_oi_lots`, `risk_free_pct` (6) |

Upstox's option chain and live quotes need a login, so the premium is the
**last trade** (the close of the last completed bar), not the bid or ask.
A thin strike can be minutes old: the chain marks those with `*`. Check
the bid and ask in Kite before buying.

## What the numbers mean (say these in plain words)

- **Premium** is the price of one share's worth of the option. One **lot**
  is fixed by NSE (RELIANCE 500, NIFTY 65, BANKNIFTY 30): you pay premium x
  lot, in full, up front. That is the most a lot can lose.
- **Intrinsic value**: what it is worth if exercised now. **Time value**:
  the rest. Time value melts to zero by expiry, fastest in the last days.
- **Delta**: how much the premium moves for ₹1 on the stock (at the money
  about 0.5; a put's is negative). **Theta**: what a day of waiting costs.
  **Vega**: the premium change for one point of implied volatility.
- **Break-even at expiry**: strike + premium for a call, strike - premium for
  a put. Intraday, the premium can rise before that.
- **Open interest**: contracts still open, in lots. Low OI and no trades
  today mean a wide spread: you lose on the way in and out.

## Steps

1. `opt.py expiries SYMBOL`: say the lot size and which expiry the pack would
   use (the near one, skipping any within 2 days).
2. `opt.py chain SYMBOL`: point out the at-the-money strike and the liquidity.
3. `opt.py pick SYMBOL --type CE` (a move up) or `--type PE` (a move down).
   Read back the premium, the cost of a lot, theta and break-even.
4. To trade it: `/india-entry SYMBOL --option CE` (or `PE`) watches the stock
   or index and picks the contract at the trigger. Then `/india-exit`,
   `/india-timemachine`, `/india-budget`, `/india-risk`, `/india-broker`.
5. Options only pass `/india-risk` when the user's own config has
   `"allow_options": true`. Never set it for them without asking.

## Rules

- Buy calls and puts only. Never suggest writing (selling) an option: the
  loss has no limit. India-risk blocks it whatever the config says.
- No new option on its expiry day. Prefer liquid strikes near the money.
- Greeks and volatility are Black-Scholes estimates on the last trade (no
  dividends, European exercise, which NSE stock options are), Black-76 on
  the future for MCX options. Say so.
- Never call a strike "cheap" or "a good bet". A far out-of-the-money
  option is cheap because it usually expires worthless.

## What it never does

It never places, sizes or checks an order, never picks a direction for the
user, and never reads a quote that needs a login.

## Safety

- Education and tooling, not financial advice, and not SEBI-registered research or advice. SEBI found
  91% of individual F&O traders lost money in FY25 (87.7% in FY26), most of it in options; buying
  options is not safer because the loss is capped: time decay works against the buyer every day.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except india-broker, and only when all three hold: india-risk
  passed that exact order today, the user typed an explicit yes for that one ticket in the chat, and the
  user clicked Allow once on Claude's own card for each Kite `place_order` call (the order tools set to
  "Needs approval", never "Always allow").
- Options only when `"allow_options": true` is in the user's own config and they confirm each trade;
  only buying, never writing. No short selling or leverage unless the config allows it.
- Broker keys live in environment variables or the MCP server's config, never in the chat.
