"""Version 1.1: NSE options end to end, several watches at once, the display
time zone, the US open, pasted prices, notifications off in tests, and the
claude.ai build. Offline, on the repo's saved real bars."""

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import unittest

import helpers
import indiacore as m

REL = helpers.fixture("RELIANCE-5m-60d.json.gz")
OPTS = helpers.fixture("options")
NOW = "2026-12-11 09:41"


def load(*parts):
    with open(helpers.wpath(*parts), encoding="utf-8") as f:
        return json.load(f)


def write_config(**kw):
    with open(helpers.wpath("config.json"), "w", encoding="utf-8") as f:
        json.dump(kw, f)


class Units(unittest.TestCase):
    def setUp(self):
        helpers.fresh_workdir()
        m._MEMO.clear()

    def tearDown(self):
        m.set_display(None)

    def test_display_zone(self):
        t = m.at(dt.date(2026, 12, 16), "18:25")
        m.set_display(None)
        self.assertEqual(m.say(t), "18:25 IST")
        m.set_display("Africa/Nairobi")
        self.assertEqual(m.say(t), "15:55 EAT/18:25 IST")
        m.set_display("Asia/Dubai")
        self.assertEqual(m.say(t), "16:55 UTC+4/18:25 IST")

    def test_us_open_moves_with_us_dst(self):
        self.assertEqual(m.us_open("CRUDEOIL", dt.date(2026, 12, 16))[0], "19:30")
        self.assertEqual(m.us_open("CRUDEOIL", dt.date(2026, 7, 15))[0], "18:30")
        self.assertEqual(m.us_open("GOLDM", dt.date(2026, 7, 15))[0], "17:50")
        self.assertEqual(m.us_open("GOLDM", dt.date(2026, 12, 16))[0], "18:50")

    def test_option_symbols(self):
        self.assertEqual(m.kite_option_symbol("RELIANCE", dt.date(2026, 12, 29), 1280, "CE", True), "RELIANCE26DEC1280CE")
        self.assertEqual(m.kite_option_symbol("NIFTY", dt.date(2026, 12, 22), 25700, "CE", False), "NIFTY26D2225700CE")
        self.assertEqual(m.kite_option_symbol("NIFTY", dt.date(2027, 1, 5), 25700, "PE", False), "NIFTY27105" + "25700PE")
        sp = m.parse_option("NIFTY26D2225700CE")
        self.assertEqual((sp["u"], sp["strike"], sp["type"], sp["day"], sp["month"]), ("NIFTY", 25700.0, "CE", 22, 12))
        self.assertEqual(m.parse_option("RELIANCE 1280 PE")["type"], "PE")
        self.assertIsNone(m.parse_option("RELIANCE"))
        self.assertEqual(m.parse_symbol("RELIANCE26DEC1280CE"), ("NFO", "RELIANCE26DEC1280CE"))

    def test_resolve_option_and_index(self):
        o = m.resolve("RELIANCE 1280 CE", dt.date(2026, 12, 11))
        self.assertEqual((o["segment"], o["lot_size"], o["kite_symbol"], o["expiry"]),
                         ("NFO", 500, "RELIANCE26DEC1280CE", "2026-12-29"))
        n = m.resolve("NIFTY", dt.date(2026, 12, 11))
        self.assertEqual((n["kind"], n["segment"]), ("index", "NSE"))
        e, note = m.choose_expiry("NIFTY", dt.date(2026, 12, 21))
        self.assertEqual(e, dt.date(2026, 12, 29))  # the 22nd is within 2 days: skipped
        self.assertIn("under 2 days", note)

    def test_black_scholes(self):
        T = m.years_to_expiry(m.at(dt.date(2026, 12, 11), "09:40"), "2026-12-29")
        iv = m.implied_vol(32.95, 1284.10, 1280, T, 0.06, "CE")
        self.assertAlmostEqual(iv, 0.252, places=3)
        self.assertAlmostEqual(m.bs_price(1284.10, 1280, T, 0.06, iv, "CE"), 32.95, places=2)
        g = m.greeks(1284.10, 1280, T, 0.06, iv, "CE")
        self.assertTrue(0.5 < g["delta"] < 0.6 and g["theta_day"] < 0)
        S = m.underlying_at(28.80, 1284.10, 1280, T, 0.06, iv, "CE")
        self.assertAlmostEqual(S, 1276.4, delta=0.2)
        self.assertIsNone(m.implied_vol(3.0, 1284.10, 1270, T, 0.06, "CE"))  # under its intrinsic value

    def test_option_charges(self):
        c = m.charges("NFO", 32.95 * 500, 32.95 * 500)
        self.assertEqual(c["brokerage"], 40.0)
        self.assertAlmostEqual(c["stt"], 24.71, places=2)
        self.assertTrue(80 < c["total"] < 90)

    def test_pasted_bars(self):
        bars = m.bars_from_text("Time\tOpen\tHigh\tLow\tClose\n18:20\t1,24,617.00\t1,24,700\t1,24,600\t1,24,690\n"
                                "18:25 124690 124800 124650 124790 1520", dt.date(2026, 12, 16))
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0][1:5], [124617.0, 124700.0, 124600.0, 124690.0])
        self.assertEqual(bars[1][5], 1520.0)
        self.assertEqual(m.clock(bars[1][0]), "18:25")
        with self.assertRaises(m.TraderError):
            m.bars_from_text("18:20 1 2 3")

    def test_notify_is_off_in_tests(self):
        self.assertFalse(m.notify("test", "nothing should show"))


class OptionTrade(unittest.TestCase):
    """RELIANCE broke out at 09:40 on 2026-12-11: buy the 1280 call."""

    @classmethod
    def setUpClass(cls):
        helpers.fresh_workdir()

    def ok(self, tool, *args):
        code, out = helpers.run(tool, *args)
        self.assertEqual(code, 0, out)
        return out

    def test_flow(self):
        out = self.ok("entry", "check", "RELIANCE", "--offline", REL, "--now", NOW, "--option", "CE",
                      "--option-offline", OPTS, "--write")
        self.assertIn("RELIANCE26DEC1280CE", out)
        e = load("entries", "RELIANCE-5m.json")
        self.assertEqual((e["option"]["premium"], e["option"]["lot_size"]), (32.95, 500))

        out = self.ok("exit", "plan", "--from", "RELIANCE", "--now", NOW, "--write")
        p = load("plan.json")
        self.assertEqual((p["segment"], p["entry"], p["stop"], p["target"]), ("NFO", 32.95, 28.8, 42.15))
        self.assertEqual((p["underlying"]["stop"], p["underlying"]["target"]), (1276.4, 1299.5))
        self.assertEqual(p["risk_per_lot"], 2075.0)

        out = self.ok("timemachine", "run", "--offline", REL, "--now", NOW, "--write")
        self.assertIn("reprice", out)
        mc = load("timemachine.json")["mc"]
        self.assertAlmostEqual(mc["target_first"] + mc["stop_first"] + mc["neither"], 100.0, places=1)

        # the example ₹500 max loss cannot hold one lot
        code, out = helpers.run("budget", "--now", NOW, "--write")
        self.assertEqual(code, 1, out)
        self.assertIn("max loss", out)

        write_config(max_loss_per_trade_inr=3000, max_daily_loss_inr=6000)
        out = self.ok("budget", "--now", NOW, "--write")
        o = load("orders.json")["orders"][0]
        self.assertEqual((o["segment"], o["qty"], o["qty_unit"], o["order_type"]), ("NFO", 1, "lots", "LIMIT"))
        self.assertEqual((o["kite"]["exchange"], o["kite"]["quantity"], o["kite"]["price"]), ("NFO", 500, 33.3))
        self.assertEqual((o["kite_stop"]["order_type"], o["kite_stop"]["trigger_price"], o["kite_stop"]["price"]),
                         ("SL", 28.8, 27.35))

        code, out = helpers.run("risk", "--now", NOW, "--no-write")
        self.assertEqual(code, 1, out)
        self.assertIn("allow_options", out)

        write_config(max_loss_per_trade_inr=3000, max_daily_loss_inr=6000, allow_options=True)
        self.ok("risk", "--now", NOW)
        out = self.ok("broker", "show", "--now", NOW)
        self.assertIn("500 shares", out)
        self.ok("broker", "approve", "--index", 1, "--reply", "yes", "--now", NOW)
        self.ok("broker", "paper", "--index", 1, "--now", NOW)
        pf = load("portfolio.json")
        self.assertEqual(pf["positions"]["RELIANCE26DEC1280CE"]["qty"], 1)

        out = self.ok("alerts", "add", "--from-plan", "--now", NOW)
        self.assertEqual(out.count("Added"), 5)

    def test_writing_is_always_blocked(self):
        helpers.fresh_workdir()
        write_config(allow_options=True, allow_short=True)
        code, out = helpers.run("broker", "flatten", "--symbol", "RELIANCE26DEC1280CE", "--qty", 1, "--price", 30,
                                "--now", NOW)
        self.assertEqual(code, 0, out)
        code, out = helpers.run("risk", "--now", NOW, "--no-write")
        self.assertEqual(code, 1, out)
        self.assertIn("writing", out)


class OptionRefusals(unittest.TestCase):
    def setUp(self):
        helpers.fresh_workdir()

    def test_put_waits_for_a_breakdown(self):
        code, out = helpers.run("entry", "check", "RELIANCE", "--offline", REL, "--now", NOW, "--option", "PE",
                                "--option-offline", OPTS)
        self.assertIn("RELIANCE26DEC1280PE", out)
        self.assertNotIn("TRIGGERED", out)

    def test_index_alone_cannot_be_planned(self):
        code, out = helpers.run("exit", "plan", "--symbol", "NIFTY", "--entry", 25700, "--or-high", 25690,
                                "--or-low", 25600, "--entry-time", "09:40", "--now", NOW)
        self.assertNotEqual(code, 0)
        self.assertIn("index", out)

    def test_options_desk(self):
        args = ["--offline", REL, "--option-offline", OPTS, "--now", NOW]
        out = helpers.run("options", "pick", "RELIANCE", "--type", "CE", *args)[1]
        self.assertIn("RELIANCE26DEC1280CE", out)
        self.assertIn("₹16,475.00", out)
        self.assertIn("Break-even at expiry: RELIANCE above 1,312.95", out)
        code, out = helpers.run("options", "expiries", "NIFTY", "--now", NOW)
        self.assertEqual(code, 0, out)
        self.assertIn("2026-12-22 Tue  weekly", out)
        code, out = helpers.run("options", "chain", "RELIANCE", "--strikes", 1, *args)
        self.assertEqual(code, 0, out)
        self.assertIn("<atm", out)
        code, out = helpers.run("options", "chain", "NATURALGAS", "--now", NOW)  # MCX options: tests/test_mcx_options.py
        self.assertNotEqual(code, 0)


class Watches(unittest.TestCase):
    def setUp(self):
        helpers.fresh_workdir()
        self.dir = os.path.join(helpers.wpath(), "bars")
        os.makedirs(self.dir)
        for s in ("RELIANCE", "HDFCBANK"):
            shutil.copy(helpers.fixture("%s-5m-60d.json.gz" % s), os.path.join(self.dir, "%s.json.gz" % s))

    def test_several_at_once_stop_at_the_first(self):
        code, out = helpers.run("entry", "watch", "RELIANCE,HDFCBANK", "--offline", self.dir,
                                "--now", "2026-12-11 09:30", "--until", "14:45")
        self.assertEqual(code, 0, out)
        self.assertIn("RELIANCE", out)
        self.assertIn("resume", out.lower())
        self.assertTrue(os.path.exists(helpers.wpath("entries", "RELIANCE-5m.json")))
        self.assertFalse(os.path.exists(helpers.wpath("entries", "HDFCBANK-5m.json")))
        code, out = helpers.run("entry", "watch", "RELIANCE,HDFCBANK", "--offline", self.dir,
                                "--now", "2026-12-11 09:30", "--until", "14:45", "--keep-going")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(helpers.wpath("entries", "HDFCBANK-5m.json")))
        code, out = helpers.run("entry", "list", "--now", "2026-12-11 14:45")
        self.assertIn("HDFCBANK", out)
        self.assertIn("RELIANCE", out)

    def test_a_close_right_at_the_cutoff_still_counts(self):
        # RELIANCE's 09:35 bar closes at 09:40 above the range: with the watch
        # ending at 09:40 the last bar must still be checked.
        code, out = helpers.run("entry", "watch", "RELIANCE", "--offline", REL,
                                "--now", "2026-12-11 09:30", "--until", "09:40")
        self.assertEqual(code, 0, out)
        self.assertIn("TRIGGERED", out)
        code, out = helpers.run("entry", "watch", "RELIANCE", "--offline", REL,
                                "--now", "2026-12-11 09:30", "--until", "09:35")
        self.assertEqual(code, 1, out)
        self.assertIn("stopped at 09:35 IST without a trigger", out)

    def test_woken_late_after_a_sleep(self):
        # The computer slept through the cutoff: the breakout during the sleep
        # is still found, and said to be late.
        code, out = helpers.run("entry", "watch", "RELIANCE", "--offline", REL,
                                "--now", "2026-12-11 10:30", "--until", "09:45")
        self.assertEqual(code, 0, out)
        self.assertIn("TRIGGERED", out)
        self.assertIn("Found late, at 10:30 IST", out)
        code, out = helpers.run("entry", "watch", "RELIANCE", "--offline", REL,
                                "--now", "2026-12-11 10:30", "--until", "09:35")
        self.assertEqual(code, 1, out)
        self.assertIn("stopped at 09:35 IST without a trigger (checked late, at 10:30 IST", out)

    def test_times_in_eat(self):
        env_tz = os.environ.get("TRADER_INDIA_TZ")
        os.environ["TRADER_INDIA_TZ"] = "Africa/Nairobi"
        try:
            code, out = helpers.run("entry", "check", "RELIANCE", "--offline", REL, "--now", NOW)
        finally:
            os.environ.pop("TRADER_INDIA_TZ")
            if env_tz:
                os.environ["TRADER_INDIA_TZ"] = env_tz
        self.assertIn("TRIGGERED 07:10 EAT/09:40 IST", out)

    def test_scanner_fno(self):
        code, out = helpers.run("scanner", "orb", "--offline", helpers.FIX, "--now", "2026-12-11 13:15",
                                "--segment", "fno", "--direction", "both", "--no-write")
        self.assertEqual(code, 0, out)
        self.assertIn("a call (CE)", out)
        code, out = helpers.run("scanner", "orb", "--offline", helpers.FIX, "--now", NOW, "--direction", "down",
                                "--no-write")
        self.assertNotEqual(code, 0)
        self.assertIn("put", out)


class ClaudeAi(unittest.TestCase):
    def test_build_check(self):
        p = subprocess.run([sys.executable, os.path.join(helpers.ROOT, "tools", "build_claude_ai.py"), "--check"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(p.returncode, 0, p.stdout.decode())


if __name__ == "__main__":
    unittest.main()


class AfterHours(unittest.TestCase):
    """Outside market hours there are no bars today: the Options Desk falls
    back to the last session's close and says so."""

    def test_last_session_close(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("opt", os.path.join(helpers.ROOT, "india-options", "opt.py"))
        opt = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(opt)
        now = dt.datetime(2026, 12, 17, 1, 30, tzinfo=m.IST)
        day = [(dt.datetime(2026, 12, 15, 0, 0, tzinfo=m.IST), 1, 2, 0.5, 1270.0, 100, 7),
               (dt.datetime(2026, 12, 16, 0, 0, tzinfo=m.IST), 1, 2, 0.5, 1240.0, 200, 9)]
        saved = (opt.bars_of, m.daily_bars)
        opt.bars_of = lambda *x, **k: []
        m.daily_bars = lambda *x, **k: day
        try:
            class A:
                spot = None
                offline = None
                option_offline = None
            px, how = opt.spot_of({"symbol": "RELIANCE"}, now, A)
            self.assertEqual(px, 1240.0)
            self.assertIn("Wed 16 Dec close", how)
        finally:
            opt.bars_of, m.daily_bars = saved


class YahooDailyLastClose(unittest.TestCase):
    """Yahoo leaves the latest daily close empty; the scanner takes it from meta."""

    def test_latest_session_is_not_lost(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("scan", os.path.join(helpers.ROOT, "india-scanner", "scan.py"))
        scan = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(scan)
        day = lambda d, hh, mm, ss=0: int(dt.datetime(2026, 12, d, hh, mm, ss, tzinfo=m.IST).timestamp())
        body = {"spark": {"result": [{"symbol": "RELIANCE.NS", "response": [{
            "timestamp": [day(14, 9, 15), day(15, 9, 15), day(16, 9, 15)],
            "indicators": {"quote": [{"close": [1283.7, 1271.0, None]}]},
            "meta": {"regularMarketPrice": 1240.0, "regularMarketTime": day(16, 15, 39, 11),
                     "regularMarketVolume": 100}}]}]}}
        saved = m.http_get
        m.http_get = lambda *x, **k: json.dumps(body)
        try:
            out, failed = scan.spark(["RELIANCE"], "3mo", "1d", 0)
        finally:
            m.http_get = saved
        d = out["RELIANCE"]
        self.assertEqual(d["c"], [1283.7, 1271.0, 1240.0])
        self.assertEqual(d["t"][-1].date(), dt.date(2026, 12, 16))
        t, c = [], []
        scan.last_close_from_meta(t, c, {"regularMarketPrice": 5.0, "regularMarketTime": day(16, 10, 0)}, "5m")
        self.assertEqual(c, [])


def _load_tool(folder, name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, os.path.join(helpers.ROOT, folder, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class OneTradeThenOnlyOnProfit(unittest.TestCase):
    """max_trades_per_day 1 + more_trades_only_after_profit: a second trade
    only after the first closed in profit, risking part of that profit."""

    def setUp(self):
        helpers.fresh_workdir()
        self.ticket = _load_tool("india-broker", "ticket")
        self.check = _load_tool("india-risk", "check")
        self.cfg = dict(m.DEFAULT_CONFIG, max_trades_per_day=1, more_trades_only_after_profit=True,
                        risk_share_of_profit_pct=50, capital_inr=11000)
        self.now = dt.datetime(2026, 12, 17, 10, 30, tzinfo=m.IST)
        self.day = "2026-12-17"

    def trade(self, buy, sell, qty=10):
        pf = {"cash": 11000.0, "positions": {}}
        pf = self.ticket.apply_fill(pf, "SWIGGY", "NSE", "buy", qty, buy, 1, self.cfg, self.day)
        return self.ticket.apply_fill(pf, "SWIGGY", "NSE", "sell", qty, sell, 1, self.cfg, self.day)

    def test_day_result_is_net_of_charges(self):
        pf = self.trade(220.0, 230.0)
        r = pf["realized"][self.day]
        self.assertEqual(r["gross"], 100.0)
        self.assertTrue(0 < r["charges"] < 5, r)
        self.assertEqual(r["net"], round(100.0 - r["charges"], 2))
        self.assertEqual(r["closed"], 1)

    def test_after_a_loss_no_more_today(self):
        pf = self.trade(220.0, 215.0)
        ok, msg = self.check.after_profit(self.cfg, pf, self.now, {}, 20.0)
        self.assertFalse(ok)
        self.assertIn("no more trades today", msg)

    def test_after_a_win_only_part_of_the_profit(self):
        pf = self.trade(220.0, 230.0)          # about ₹97 net
        net = pf["realized"][self.day]["net"]
        ok, msg = self.check.after_profit(self.cfg, pf, self.now, {}, net * 0.4)
        self.assertTrue(ok, msg)
        self.assertIn("stays positive", msg)
        ok, msg = self.check.after_profit(self.cfg, pf, self.now, {}, net * 0.6)
        self.assertFalse(ok)
        self.assertIn("over 50%", msg)
        ok, msg = self.check.after_profit(self.cfg, pf, self.now, {"BHEL": 5}, 1.0)
        self.assertFalse(ok)
        self.assertIn("still open", msg)

    def test_off_by_default(self):
        pf = self.trade(220.0, 230.0)
        ok, msg = self.check.after_profit(m.DEFAULT_CONFIG, pf, self.now, {}, 1.0)
        self.assertEqual((ok, msg), (False, None))


class WatchStartedEarly(unittest.TestCase):
    def setUp(self):
        helpers.fresh_workdir()

    def test_sleeps_until_the_range_then_triggers(self):
        # started at 07:00 IST, two hours before the open: no bar-by-bar
        # polling of a closed market, then the 09:40 trigger as usual
        code, out = helpers.run("entry", "watch", "RELIANCE", "--offline", REL, "--now", "2026-12-11 07:00")
        self.assertEqual(code, 0, out)
        self.assertIn("TRIGGERED 09:40 IST", out)
        self.assertLessEqual(out.count("pre-open"), 1, out)

    def test_put_triggers_have_their_own_file(self):
        entry = _load_tool("india-entry", "entry")
        self.assertEqual(entry.entry_name("NIFTY", 5), "NIFTY-5m.json")
        self.assertEqual(entry.entry_name("NIFTY", 5, "down"), "NIFTY-5m-down.json")
        self.assertEqual(entry.entry_name("M&M", 1, "up"), "M_M-1m.json")
