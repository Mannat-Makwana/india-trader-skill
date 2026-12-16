---
name: india-analyst
description: >-
  Earnings Analyst for NSE companies. Reads a company's reported quarterly and
  annual numbers (Yahoo Finance's fundamentals for SYMBOL.NS, consolidated,
  in rupees crore) and sums up what changed: revenue, operating income, net
  income, gross / operating / net margins and EPS where available, each
  quarter against the same quarter a year earlier, plus the trailing twelve
  months and the last four financial years. Shows missing quarters as
  missing, flags stale data, and reads a results press release or an
  earnings call transcript when you paste one. Use when the user says "how
  were TCS's results", "analyze the earnings", "what changed this quarter",
  "is revenue growing", "compare margins", "sum up the con call", "results
  this week", or before trading a stock around its results.
argument-hint: "SYMBOL [--quarters 8]"
---

# india-analyst

The Earnings Analyst puts a company's reported numbers in one table so the
user can see what changed. It reads numbers; it does not value the company
and does not say whether to buy it.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/facts.py" TCS
python3 "${CLAUDE_SKILL_DIR}/facts.py" RELIANCE --quarters 8
python3 "${CLAUDE_SKILL_DIR}/facts.py" INFY --json
```

## Data, and its limits

- Yahoo Finance's fundamentals time series for `SYMBOL.NS` (free,
  unofficial): operating revenue, cost of revenue, operating income, pretax
  income, net income (after minority interest) and EPS when Yahoo has it.
- Yahoo's history for Indian companies has GAPS (on 2026-12-16 every company
  checked was missing the quarter ending 2025-09-30) and some companies,
  banks especially, stop updating. The tool never fills a gap: a missing
  quarter is listed as missing, a year-on-year change is only given when the
  same quarter a year earlier is there, the trailing twelve months only when
  the last four quarters are, and it prints STALE when the newest quarter is
  more than about five months old.
- Banks and NBFCs report interest income, not "revenue" in the usual sense:
  their margins here mean little.
- The official numbers are the company's results filed with NSE/BSE. Say so.
- Commodities have no company results: send those to `/india-news`.

## Steps

1. Run `facts.py SYMBOL`. Read back the newest quarter: revenue and net
   income with their y/y change, the margins, and anything that moved a lot.
2. Say the gaps and the STALE line if printed, plainly.
3. If the user pastes a results press release or a con-call transcript, read
   it and pull out what management said about the quarter (guidance, one-offs,
   segment numbers). Quote, do not invent; mark what is the company's claim.
4. Results are usually announced after the board meeting the company
   intimates to the exchange in advance. If results are due today or
   tomorrow, say so: an intraday breakout before results is a different trade.

## Example

```
TCS (TATA CONSULTANCY SERV LT): consolidated results, rupees crore (Yahoo Finance, unofficial).
quarter        revenue      y/y  op.income      y/y   net inc.      y/y  gross%     op%    net%      EPS
2025-06-30      63,437              15,539              12,760             44.4    24.5    20.1        -
2026-06-30      72,275   +13.9%     17,401   +12.0%     13,349    +4.6%    44.8    24.1    18.5        -
2026-09-30      73,188              17,553              13,884             40.9    24.0    19.0        -
Missing from Yahoo: the quarters ending 2025-09-30. Not filled in; no y/y where the year-earlier quarter is missing.
```

## What it never does

It never invents or estimates a missing number, never values a company,
never says a result is good for the stock, and never places, sizes or checks
an order.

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
