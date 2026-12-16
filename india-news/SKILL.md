---
name: india-news
description: >-
  News Monitor for NSE stocks, indices, options and MCX commodities. Tracks
  headlines on every name you watch (an option's news is its stock's) (Google News, India edition) and how far each
  one is from the previous close (Upstox candles). Shows only what is new
  since the last check, newest first, in your time zone, tags each item
  (results, analyst, deal, corporate action like dividend/bonus/block deal,
  regulatory like SEBI/RBI, management, macro like RBI policy/OPEC/rupee,
  halt or circuit) and never repeats one. Use when the user says "any news
  on Reliance", "why is this moving", "why is crude up", "what's the news on
  my watchlist", "morning briefing", "pre-market news", "monitor the news",
  "did anything break", or after /india-scanner finds setups.
argument-hint: "--tickers RELIANCE,MCX:CRUDEOIL [--hours 12]"
---

# india-news

The News Monitor answers "what is moving it?" before a trade. It reads
headlines, not filings, and a headline is a lead, not a fact.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/news.py" --tickers RELIANCE,TCS,MCX:CRUDEOIL     # last 12 hours, new only
python3 "${CLAUDE_SKILL_DIR}/news.py" --tickers HDFCBANK --hours 24 --all     # everything in the window
python3 "${CLAUDE_SKILL_DIR}/news.py" --watchlist                              # the scanner's hits
python3 "${CLAUDE_SKILL_DIR}/news.py" --tickers GOLDM --no-move --max 12
python3 "${CLAUDE_SKILL_DIR}/news.py" --tickers NIFTY,RELIANCE26DEC1280CE      # an index; an option -> RELIANCE
```

## What it reads and writes

| source / file | what |
| --- | --- |
| Google News RSS (news.google.com, en-IN) | one search per name: the company's name for a stock ("Reliance Industries"), a phrase for a commodity ("crude oil price", "gold price India") |
| Upstox candles | the previous close and the last 1-minute close, for the move |
| `trader-india/watchlist.json` | the scanner's hits, for `--watchlist` |
| `trader-india/state/news.json` | which items were shown (kept 7 days), so nothing repeats |

## Tags

`results` (quarter, profit, revenue, EBITDA), `analyst` (target price,
upgrade, downgrade, brokerages), `deal` (acquisition, stake, order win),
`corporate` (dividend, bonus, split, buyback, block or bulk deal, promoter
pledge, QIP, OFS), `regulatory` (SEBI, RBI, CCI, ED, penalty, probe, NCLT),
`management` (CEO, MD, resigns, appoints), `halt` (upper or lower circuit,
suspended, F&O ban), `macro` (RBI policy, inflation, GDP, Fed, OPEC, rupee,
crude, FII/DII flows), otherwise `general`. Tags are keyword matches: a
hint for reading, not a classification you can trust blindly.

## Steps

1. Run it for the names the user is looking at, or `--watchlist` after the scan.
2. Lead with the move (last vs previous close), then the newest tagged items.
   Say how many more there are.
3. If a `results` or `regulatory` item is fresh, say so plainly: results
   days move stocks far beyond an opening range, and SEBI or exchange actions
   (a circuit, an F&O ban) change what can be traded.
4. For a commodity, the big movers are often outside India: US inventory data
   and OPEC for crude, the Fed and the dollar for gold and silver, US weather
   for natural gas. Many land in the MCX evening session.
5. Never summarise a headline into a fact it does not state. Offer the link.
6. Hand on to `/india-entry`.

## What it never does

It never places, sizes or checks an order, never calls a headline verified,
never says news makes a trade good or bad, and never shows an item twice
(unless `--all`).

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
