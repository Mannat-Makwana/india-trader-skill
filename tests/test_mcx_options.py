"""MCX options (CRUDEOIL, CRUDEOILM, GOLDM, SILVERM, ...): symbols, Black-76
on the future, charges with CTT, Kite's quantity in lots, and a crude call
taken end to end. Offline: the real CRUDEOIL bars of 15 Dec 2026 and a test
option list (tests/fixtures/mcx_opt.json) whose premiums are Black-76 at 35%
on those bars."""

import datetime as dt
import json
import unittest

import helpers
import indiacore as m

CRUDE = helpers.fixture("CRUDEOIL-5m-60d.json.gz")
OPTS = helpers.fixture("mcx_options")
NOW = "2026-12-15 10:00"


def load(*parts):
    with open(helpers.wpath(*parts), encoding="utf-8") as f:
        return json.load(f)


def write_config(**kw):
    with open(helpers.wpath("config.json"), "w", encoding="utf-8") as f:
        json.dump(kw, f)


class Core(unittest.TestCase):
    def setUp(self):
        helpers.fresh_workdir()
        m._MEMO.clear()

    def test_symbols(self):
        self.assertEqual(m.parse_symbol("CRUDEOILM27JAN7250CE"), ("MCXO", "CRUDEOILM27JAN7250CE"))
        self.assertEqual(m.parse_symbol("MCX:GOLDM26DEC132000CE")[0], "MCXO")
        p = m.parse_option("GOLDM26DEC132000CE")
        self.assertEqual((p["u"], p["strike"], p["type"]), ("GOLDM", 132000.0, "CE"))
        self.assertEqual(m.parse_symbol("NIFTY26D2225700CE")[0], "NFO")  # NSE weekly is untouched
        self.assertEqual(m.parse_symbol("RELIANCE26DEC1280CE")[0], "NFO")
        self.assertTrue(m.is_option_seg("MCXO") and m.is_option_seg("NFO") and not m.is_option_seg("MCX"))

    def test_resolve(self):
        o = m.resolve("CRUDE 7150 CE", dt.date(2026, 12, 15))
        self.assertEqual((o["segment"], o["exchange"], o["symbol"]), ("MCXO", "MCX", "CRUDEOIL27JAN7150CE"))
        self.assertEqual((o["lot_size"], o["lot_desc"], o["unit"], o["on_future"]), (100.0, "100 bbl", "bbl", True))
        self.assertEqual(o["underlying_contract"], "CRUDEOIL FUT 19 JAN 27")
        self.assertEqual(m.instrument_for("CRUDEOIL27JAN7150CE", "MCXO", dt.date(2026, 12, 15))["symbol"],
                         "CRUDEOIL27JAN7150CE")

    def test_kite_lot(self):
        self.assertEqual(m.kite_lot("NFO", 75), 75)   # NSE options: Kite counts shares
        self.assertEqual(m.kite_lot("MCXO", 100), 1)  # MCX options and futures: lots
        self.assertEqual(m.kite_lot("MCX", 100), 1)

    def test_quote_units(self):
        self.assertEqual(m.mcx_quote(100, 10, "GRMS"), ("100 g", "10 g"))  # gold mini: per 10 g
        self.assertEqual(m.mcx_quote(5, 5, "KGS"), ("5 kg", "kg"))
        self.assertEqual(m.mcx_quote(10, 10, "BBL"), ("10 bbl", "bbl"))

    def test_black76_round_trip(self):
        F, K, T, r = 7234.0, 7250.0, 29.19 / 365, 0.06
        p = m.bs_price(F, K, T, r, 0.386, "CE", fut=True)
        self.assertAlmostEqual(m.implied_vol(p, F, K, T, r, "CE", True), 0.386, places=4)
        self.assertAlmostEqual(m.underlying_at(p, F, K, T, r, 0.386, "CE", True), F, places=1)
        g = m.greeks(F, K, T, r, 0.386, "CE", fut=True)
        self.assertTrue(0.45 < g["delta"] < 0.55 and g["theta_day"] < 0)
        # an option on a future is worth less than the same option on a spot price (no carry)
        self.assertLess(p, m.bs_price(F, K, T, r, 0.386, "CE"))

    def test_charges(self):
        c = m.charges("MCXO", 3055.0, 3500.0)
        self.assertAlmostEqual(c["ctt"], 1.75, places=2)  # 0.05% of the sell premium only
        self.assertAlmostEqual(c["total"], 52.28, places=2)

    def test_expiry_time(self):
        o = m.resolve("CRUDEOIL27JAN7150CE", dt.date(2026, 12, 15))
        T = m.opt_T(m.at(dt.date(2027, 1, 15), "12:00"), o)
        self.assertGreater(T * 365, 0.45)  # expires near midnight, not at 15:30


class CrudeCall(unittest.TestCase):
    """CRUDEOIL broke its range at 09:55 on 2026-12-15: buy the 7150 call."""

    @classmethod
    def setUpClass(cls):
        helpers.fresh_workdir()

    def ok(self, tool, *args):
        code, out = helpers.run(tool, *args)
        self.assertEqual(code, 0, out)
        return out

    def test_flow(self):
        out = self.ok("entry", "check", "CRUDEOIL", "--offline", CRUDE, "--now", NOW, "--option", "CE",
                      "--option-offline", OPTS, "--write")
        self.assertIn("CRUDEOIL27JAN7150CE", out)
        self.assertIn("lot 100 bbl = ₹28,230.00 a lot", out)
        o = load("entries", "CRUDEOIL-5m.json")["option"]
        self.assertEqual((o["premium"], o["segment"], o["on_future"]), (282.3, "MCXO", True))
        self.assertAlmostEqual(o["iv"], 0.35, places=3)  # the fixture's own volatility, recovered

        out = self.ok("exit", "plan", "--from", "CRUDEOIL", "--now", NOW, "--write")
        self.assertIn("Black-76", out)
        p = load("plan.json")
        self.assertEqual((p["segment"], p["entry"], p["stop"], p["target"]), ("MCXO", 282.3, 274.2, 298.8))
        self.assertEqual((p["underlying"]["stop"], p["underlying"]["target"]), (7115.0, 7163.0))
        self.assertEqual((p["risk_per_lot"], p["flat_by"]), (810.0, "23:25"))

        out = self.ok("timemachine", "run", "--offline", CRUDE, "--now", NOW, "--write")
        self.assertIn("with Black-76", out)
        mc = load("timemachine.json")["mc"]
        self.assertAlmostEqual(mc["target_first"] + mc["stop_first"] + mc["neither"], 100.0, places=1)

        # ₹500 cannot hold one CRUDEOIL lot (₹1,100 at the stop from the limit price)
        code, out = helpers.run("budget", "--now", NOW, "--write")
        self.assertEqual(code, 1, out)
        self.assertIn("max loss", out)

        write_config(max_loss_per_trade_inr=3000, max_daily_loss_inr=6000, capital_inr=100000)
        out = self.ok("budget", "--now", NOW, "--write")
        self.assertIn("MCX option, lot 100 bbl", out)
        self.assertIn("CTT", out)
        o = load("orders.json")["orders"][0]
        self.assertEqual((o["segment"], o["qty"], o["qty_unit"], o["order_type"]), ("MCXO", 2, "lots", "LIMIT"))
        self.assertEqual((o["kite"]["exchange"], o["kite"]["quantity"], o["kite"]["price"]), ("MCX", 2, 285.2))
        self.assertEqual((o["kite_stop"]["order_type"], o["kite_stop"]["trigger_price"]), ("SL", 274.2))

        code, out = helpers.run("risk", "--now", NOW, "--no-write")
        self.assertEqual(code, 1, out)
        self.assertIn("allow_options", out)

        write_config(max_loss_per_trade_inr=3000, max_daily_loss_inr=6000, capital_inr=100000, allow_options=True)
        out = self.ok("risk", "--now", NOW)
        self.assertIn("Cash after: ₹42,960.00", out)  # the premium is paid in full: 2 x 100 x 285.20
        out = self.ok("broker", "show", "--now", NOW)
        self.assertIn("MCX option, a lot is 100 bbl", out)
        self.ok("broker", "approve", "--index", 1, "--reply", "yes", "--now", NOW)
        self.ok("broker", "paper", "--index", 1, "--now", NOW)
        pf = load("portfolio.json")
        self.assertEqual((pf["positions"]["CRUDEOIL27JAN7150CE"]["qty"], pf["cash"]), (2, 42960.0))

        out = self.ok("alerts", "add", "--from-plan", "--now", NOW)
        self.assertEqual(out.count("Added"), 5)
        self.assertIn("CRUDEOIL FUT 19 JAN 27", out)  # the signal's levels on the very future watched

        later = "2026-12-15 11:00"
        self.ok("broker", "flatten", "--symbol", "CRUDEOIL27JAN7150CE", "--qty", 2, "--price", 298.8, "--now", later)
        self.ok("risk", "--now", later)
        self.ok("broker", "approve", "--index", 1, "--reply", "yes", "--now", later)
        out = self.ok("broker", "paper", "--index", 1, "--now", later)
        self.assertIn("Today so far", out)
        day = load("portfolio.json")["realized"]["2026-12-15"]
        self.assertEqual((day["gross"], day["closed"]), (-280.0, 1))  # (283.80 - 285.20) x 100 x 2


class Desk(unittest.TestCase):
    def setUp(self):
        helpers.fresh_workdir()

    def test_pick(self):
        out = helpers.run("options", "pick", "CRUDEOIL", "--type", "CE", "--offline", CRUDE, "--option-offline", OPTS,
                          "--now", "2026-12-15 09:56")[1]
        self.assertIn("CRUDEOIL27JAN7150CE", out)
        self.assertIn("per bbl", out)
        self.assertIn("Black-76", out)
        self.assertIn("devolvement", out)

    def test_no_options(self):
        code, out = helpers.run("options", "chain", "NATURALGAS", "--now", NOW)
        self.assertNotEqual(code, 0)
        self.assertIn("no live options", out)


if __name__ == "__main__":
    unittest.main()
