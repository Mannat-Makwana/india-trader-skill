"""Pieces of each tool on their own: the broker's yes parser, the scanner's
setups and RSI, the news feed parser and tags, the time machine's verdict,
and the analyst's quarters, gaps and year-on-year change."""

import datetime as dt
import json
import unittest

import helpers

import indiacore as m
import ticket
import scan
import news
import timemachine
import facts

ORDER = {"symbol": "RELIANCE", "tradingsymbol": "RELIANCE", "qty": 55, "stop": 1276.4, "target": 1299.5,
         "limit_price": None, "plan": {"entry": 1284.1}}


class ExplicitYes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.fresh_workdir()

    def yes(self, reply):
        return ticket.is_explicit_yes(reply, ORDER, 1)[0]

    def test_accepted(self):
        for r in ("yes", "Yes.", "y", "YES!", "haan", "yes 55 RELIANCE", "yes, place order 1", "yes at 1284.1", "yes at ₹1,284.10", "yes at 1284.10",
                  "confirm"):
            self.assertTrue(self.yes(r), r)

    def test_rejected(self):
        for r in ("", "sure", "ok", "go ahead", "no", "yes to all", "yes both", "yes, but wait", "yes don't",
                  "yes 100 RELIANCE", "yes at 1300", "yes buy TCS", "yes order 2", "maybe yes", "yes cancel", "yes 1276.40 stop"):
            self.assertFalse(self.yes(r), r)


class ScannerSetups(unittest.TestCase):
    def test_breakout_20d(self):
        c = [100.0] * 20 + [101.0]
        self.assertIn("breakout_20d", scan.setups(c))
        self.assertNotIn("breakout_20d", scan.setups([100.0] * 21))

    def test_bull_flag(self):
        c = [100.0] * 5 + [100 + 2 * i for i in range(11)] + [120, 121, 119.5, 120.5, 120]
        self.assertIn("bull_flag", scan.setups(c))

    def test_rsi_oversold_and_bounce(self):
        down = [200 - 3 * i for i in range(30)]
        self.assertLess(scan.rsi(down)[-1], 30)
        self.assertIn("oversold", scan.setups(down))
        self.assertIn("oversold_bounce", scan.setups(down + [down[-1] + 0.5]))

    def test_rsi_bounds(self):
        up = [100 + i for i in range(30)]
        self.assertEqual(scan.rsi(up)[-1], 100.0)
        self.assertEqual(scan.rsi([1, 2, 3]), [None, None, None])

    def test_orb_scan_offline(self):
        helpers.fresh_workdir()
        code, out = helpers.run("scanner", "orb", "--offline", helpers.FIX, "--now", "2026-12-11 10:15",
                                "--symbols", "RELIANCE,HDFCBANK", "--commodities", "CRUDEOIL,GOLDM")
        self.assertIn("RELIANCE", out)
        self.assertIn("09:40", out)

    def test_no_hits_replaces_old_watchlist(self):
        helpers.fresh_workdir()
        m.write_json(helpers.wpath("watchlist.json"), {"mode": "orb", "as_of": "2026-12-10 10:00",
                                                       "hits": [{"symbol": "TCS", "segment": "NSE"}]})
        code, out = helpers.run("scanner", "orb", "--offline", helpers.FIX, "--now", "2026-12-11 10:15",
                                "--symbols", "HDFCBANK", "--segment", "nse")
        self.assertEqual(code, 1, out)
        with open(helpers.wpath("watchlist.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["hits"], [])

    def test_orb_scan_closed(self):
        helpers.fresh_workdir()
        code, out = helpers.run("scanner", "orb", "--offline", helpers.FIX, "--now", "2026-12-12 10:15")
        self.assertEqual(code, 1)


class News(unittest.TestCase):
    def test_parse_fixture(self):
        with open(helpers.fixture("gnews-RELIANCE.xml"), encoding="utf-8") as f:
            items = news.parse_rss(f.read())
        self.assertEqual(len(items), 6)
        self.assertTrue(all(i["when"] is not None and i["when"].utcoffset() == dt.timedelta(hours=5, minutes=30)
                            for i in items))
        self.assertEqual(items, sorted(items, key=lambda x: x["when"], reverse=True))
        self.assertTrue(all(i["source"] and not i["title"].endswith(i["source"]) for i in items))

    def test_tags(self):
        self.assertIn("results", news.tag("TCS Q3 results: net profit rises 12%"))
        self.assertIn("regulatory", news.tag("SEBI imposes penalty on promoter"))
        self.assertIn("macro", news.tag("RBI keeps repo rate unchanged"))
        self.assertEqual(news.tag("A quiet day"), ["general"])

    def test_offline_cli_dedupes(self):
        helpers.fresh_workdir()
        args = ("--tickers", "RELIANCE", "--offline", helpers.fixture("gnews-RELIANCE.xml"), "--hours", 100000,
                "--now", "2026-12-16 17:00", "--no-move")
        code, first = helpers.run("news", *args)
        self.assertEqual(code, 0, first)
        code, second = helpers.run("news", *args)
        self.assertNotIn("Jio Platforms", second)


class Verdict(unittest.TestCase):
    def mc(self, t, s, avg=0.0):
        return {"target_first": t, "stop_first": s, "neither": 100 - t - s, "until": "15:10", "avg_r": avg}

    def test_coin_flip_at_1r(self):
        lines, lean = timemachine.verdict(self.mc(48, 52), 1)
        self.assertTrue(lines[0].startswith("Close to a coin flip"))
        self.assertEqual(lean, "even")

    def test_break_even_at_2r(self):
        lines, lean = timemachine.verdict(self.mc(33, 67), 2)
        self.assertTrue(lines[0].startswith("Close to break-even"))

    def test_strong(self):
        lines, lean = timemachine.verdict(self.mc(80, 20, 0.5), 1)
        self.assertTrue(lines[0].startswith("Strongly toward the target"))

    def test_neither_and_avg_r_lines(self):
        lines, lean = timemachine.verdict(self.mc(10, 40, 0.2), 1)
        self.assertEqual(lean, "stop")
        self.assertTrue(any("hit neither" in x for x in lines))
        self.assertTrue(any("the other way" in x for x in lines))


class Analyst(unittest.TestCase):
    def setUp(self):
        with open(helpers.fixture("fundamentals-TCS.json"), encoding="utf-8") as f:
            self.res = facts.analyse(facts.parse(json.load(f)), 8)

    def test_gap_not_filled(self):
        self.assertIn("2025-09-30", self.res["gaps"])
        self.assertNotIn("2025-09-30", [r["quarter"] for r in self.res["rows"]])
        self.assertIsNone(self.res["ttm"])

    def test_yoy_only_with_year_earlier_quarter(self):
        rows = {r["quarter"]: r for r in self.res["rows"]}
        self.assertAlmostEqual(rows["2026-06-30"]["revenue_yoy"], 13.9, places=1)
        self.assertNotIn("revenue_yoy", rows["2026-09-30"])

    def test_margins(self):
        r = self.res["rows"][-1]
        self.assertAlmostEqual(r["operating_margin"], r["operating_income"] / r["revenue"] * 100)

    def test_commodity_refused(self):
        helpers.fresh_workdir()
        code, out = helpers.run("analyst", "GOLDM")
        self.assertNotEqual(code, 0)
        self.assertIn("commodity", out)


if __name__ == "__main__":
    unittest.main()
