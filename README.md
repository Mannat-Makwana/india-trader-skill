# The India Trader skill

10 Claude skills for intraday trading on **NSE stocks** and **MCX commodity
futures**: scan the market, track the news, time every entry and exit, and
replay 10,000 outcomes before you risk a rupee.

Free, MIT, plain Python with nothing to pip install, no signup and no API key
for the data. It reads free public data: Upstox's public instrument files and
candle API, Yahoo Finance charts and fundamentals for `.NS` symbols, and
Google News (India edition).

No trade goes through until you say yes. Nothing in this pack can place an
order on its own, and paper trading is the default.

> Adapted from [Jake Schincariol's Day Trader skill](https://github.com/Jakeschincariol/day-trader-skill)
> (MIT), which is built for US stocks. This version keeps its method (scan →
> news → entry → exit → time machine → budget → risk → broker) and rebuilds
> every tool for Indian markets: IST sessions, NSE and MCX holidays, ticks,
> lots, Zerodha's charges and the Zerodha Kite broker.

## Install

In Claude Code, as a plugin:

```
/plugin marketplace add Mannat-Makwana/india-trader-skill
/plugin install india-trader-skill@india-trader-skill
```

As a plugin the skills show up as `/india-trader-skill:india-scanner` and so
on. For plain `/india-scanner`, copy the folders instead. **Copy
`india-core` too**: every tool imports it.

```bash
git clone https://github.com/Mannat-Makwana/india-trader-skill.git
cp -r india-trader-skill/india-* ~/.claude/skills/
```

Python 3.9 or newer. Everything the tools write goes into `trader-india/` in
the folder you run Claude from (set `TRADER_INDIA_DIR` to put it elsewhere).

## The ten

| skill | what it does |
| --- | --- |
| **india-scanner** | Builds the list (about 2,800 NSE stocks plus the non-agri MCX futures), runs a pre-market scan of daily closes (20-day breakout, bull flag, reclaimed the 20-day average, oversold, oversold bounce) and an intraday opening-range breakout scan |
| **india-news** | Google News headlines per stock or commodity, tagged (results, analyst, corporate action, SEBI/RBI, macro, circuit) with the move from the previous close; only what is new |
| **india-entry** | Watches a setup bar by bar and calls the entry on the first 5-minute (or 1-minute) bar that CLOSES above the opening-range high or your level |
| **india-exit** | Sets the stop (range midpoint, range low, a price, a percent or ATR) and the target (2R by default) before you enter, rounded to the tick, with the flat-by time |
| **india-timemachine** | Replays the rest of the session 10,000 times from the instrument's own last 60 days of 5-minute bars, plus every real past session, and gives one honest verdict |
| **india-budget** | Sizes in whole shares or whole lots inside your max loss per trade (Zerodha's charges included), position cap, max order and cash or estimated MCX margin |
| **india-risk** | Checks every order against your limits: stop required, max loss, reward:risk, daily loss, trades a day, the IST entry window, holidays, duplicates. PASS or BLOCK |
| **india-broker** | Paper by default. Shows each order as a ticket in Zerodha Kite's order format and only goes live through three gates: a risk PASS, your typed yes, and Allow once on Claude's own card |
| **india-alerts** | Stop, target and flat-by alerts from the plan in one go, plus price, percent, time and opening-bell alerts; knows when NSE and MCX are open |
| **india-analyst** | An NSE company's quarterly results: revenue, operating and net income, margins, year-on-year change, trailing 12 months, with gaps shown as gaps |

## A trade, start to finish

Friday 11 December 2026, RELIANCE, the example config (₹1,00,000 capital,
₹500 max loss a trade). These numbers come from the repo's saved real bars
and are the tests' expected values.

1. **Scan** at 10:15: RELIANCE closed above its 9:15-9:30 range at 09:40.
2. **Entry**: range 1,269.00 to 1,283.90. TRIGGERED at 09:40 at 1,284.10
   (the 09:35 bar closed above the high).
3. **Exit plan**: stop 1,276.40 (range midpoint, rounded down to the tick),
   target 1,299.50 (2R), risk 7.70 a share, flat by 15:10.
4. **Time machine**: 10,000 replays: target first 22.6%, stop first 63.3%,
   neither 14.1%. The same rule on 37 past sessions fired 22 times: 4
   targets, 11 stops, 7 neither. Verdict: *leans toward the stop*.
5. **Budget**: 55 shares (decided by the max loss): ₹70,625.50, loss at the
   stop ₹423.50 plus about ₹72.14 charges = ₹495.64.
6. **Risk**: PASS at 09:41. At 09:25 it would have been BLOCKED (no NSE
   entries before 09:30).
7. **Broker** (paper): the ticket, your "yes", a simulated fill.
8. **Alerts**: the stop rang at 10:50. The time machine had said the odds leaned that way.

For commodities: the same ₹500 max loss refuses a full CRUDEOIL lot (₹100 a
lot per ₹1 move, a 16-point stop = ₹1,600) and sizes 2 lots of CRUDEOILM
instead. MCX contracts roll to the next month 3 days before expiry, and the
MCX close moves between 23:30 and 23:55 with US daylight saving time. The
tools work that out.

## Data, and what it cannot do

- **Free and unofficial.** Upstox's public endpoints and Yahoo Finance are
  not exchange feeds. They can lag, change or stop. Bars are 1- and
  5-minute bars, never ticks or live quotes.
- **No NSE/BSE website data.** nseindia.com and bseindia.com block
  scripts, so there are no bulk/block deal or insider (SAST/PIT) feeds. The
  original pack's congressional-trades tracker (US law) has no Indian
  equivalent and is left out.
- **Holidays.** The 2026 NSE and MCX holiday lists are built in. **Add 2027
  in `trader-india/config.json` (`holidays`) when the exchanges publish
  them.** Until then the tools warn that the year is not loaded.
- **Fundamentals** from Yahoo have gaps and go stale for some companies
  (banks especially). The analyst shows gaps, never fills them.
- **Charges** are Zerodha's published rates (read 2026-12-16), editable in
  the config. **MCX margin** is an estimate (15% of the contract value); the
  real SPAN margin changes daily.
- **Long only, intraday (MIS), no options**, unless you change the config.

## Going live with Zerodha Kite

Paper trading needs nothing. For live orders you need Zerodha's own MCP
server ([zerodha/kite-mcp-server](https://github.com/zerodha/kite-mcp-server)),
self-hosted with your own Kite Connect API key (the hosted
`mcp.kite.trade` is read-only for trading). Set its order tools to
**Needs approval**, keep your keys in its config (never in the chat), and
flip `"paper": false` yourself. The full steps are in
[india-broker/SKILL.md](india-broker/SKILL.md).

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Offline: the tests run on real saved bars in `tests/fixtures/` and never touch the network.

## Not financial advice

This is education and tooling. It is not investment advice and not
SEBI-registered research. A PASS from the risk manager is a rules check, not
a recommendation, and a simulation is not a prediction. SEBI's own study
found that about 7 in 10 individual intraday equity traders lost money in
FY2022-23. Trade only money you can afford to lose.

## Licence

MIT. Original work © 2026 Jake Schincariol; India adaptation © 2026 Mannat Makwana. See [LICENSE](LICENSE).
