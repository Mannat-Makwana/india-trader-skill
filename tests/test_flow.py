"""The whole pack end to end, offline, on RELIANCE's real 5-minute bars of
Friday 2026-12-11 (the worked example in the README and the SKILL.md files):
entry -> exit -> time machine -> budget -> risk -> broker (paper) -> alerts.
And crude oil: a full lot is refused, the mini contract is sized in lots."""

import json
import unittest

import helpers

REL = helpers.fixture("RELIANCE-5m-60d.json.gz")
CRUDE = helpers.fixture("CRUDEOIL-5m-60d.json.gz")
NOW = "2026-12-11 09:41"


def load(*parts):
    with open(helpers.wpath(*parts), encoding="utf-8") as f:
        return json.load(f)


class RelianceDay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helpers.fresh_workdir()

    def ok(self, tool, *args):
        code, out = helpers.run(tool, *args)
        self.assertEqual(code, 0, out)
        return out

    def test_flow(self):
        # 1. entry: waiting while the 09:35 bar forms, triggered once it closes
        code, out = helpers.run("entry", "check", "RELIANCE", "--offline", REL, "--now", "2026-12-11 09:37")
        self.assertIn("WAITING", out)
        out = self.ok("entry", "check", "RELIANCE", "--offline", REL, "--now", NOW, "--write")
        self.assertIn("TRIGGERED 09:40 IST at 1,284.10", out)
        e = load("entry.json")
        self.assertEqual((e["or_high"], e["or_low"], e["price"], e["bar_index"]), (1283.9, 1269.0, 1284.1, 5))

        # 2. exit plan: midpoint stop rounded down to the tick, 2R target
        self.ok("exit", "plan", "--now", NOW, "--write")
        p = load("plan.json")
        self.assertEqual((p["stop"], p["target"], p["risk_per_unit"], p["flat_by"]), (1276.4, 1299.5, 7.7, "15:10"))

        # 3. time machine: repeatable, seed 19
        self.ok("timemachine", "run", "--offline", REL, "--now", NOW, "--write")
        t = load("timemachine.json")
        mc = t["mc"]
        self.assertEqual((mc["replays"], mc["seed"], mc["start"], mc["until"]), (10000, 19, "09:40", "15:10"))
        self.assertEqual((mc["target_first"], mc["stop_first"], mc["neither"]), (22.6, 63.3, 14.1))
        h = t["history"]
        self.assertEqual((h["sessions"], h["fired"], h["target"], h["stop"], h["neither"]), (37, 22, 4, 11, 7))
        self.assertTrue(t["verdict"][0].startswith("Leans toward the stop"))
        self.ok("timemachine", "run", "--offline", REL, "--now", NOW, "--json")  # same run, no write

        # 4. budget: 55 shares, decided by the max loss including charges
        out = self.ok("budget", "--now", NOW, "--write")
        o = load("orders.json")["orders"][0]
        self.assertEqual((o["qty"], o["product"], o["order_type"]), (55, "MIS", "MARKET"))
        self.assertEqual(o["kite"]["quantity"], 55)
        self.assertEqual((o["kite_stop"]["order_type"], o["kite_stop"]["trigger_price"], o["kite_stop"]["price"]),
                         ("SL", 1276.4, 1270.0))
        self.assertIn("₹495.64", out)

        # 5. risk: blocked before 09:30, passed at 09:41
        code, out = helpers.run("risk", "--now", "2026-12-11 09:25", "--no-write")
        self.assertEqual(code, 1)
        self.assertIn("window", out)
        self.ok("risk", "--now", NOW)
        v = load("state", "risk.json")["verdicts"][0]
        self.assertEqual(v["verdict"], "PASS")
        self.assertEqual(v["info"]["max_loss_total"], 495.64)

        # 6. broker: only an explicit yes for this one ticket, then a paper fill
        out = self.ok("broker", "show", "--now", NOW)
        self.assertIn("READY", out)
        for reply in ("sure", "yes to all", "yes buy TCS", "yes, but wait", "no"):
            code, out = helpers.run("broker", "approve", "--index", 1, "--reply", reply, "--now", NOW)
            self.assertIn("Not recorded", out, reply)
        code, out = helpers.run("broker", "paper", "--index", 1, "--now", NOW)
        self.assertNotEqual(code, 0, "a paper fill without a yes must be refused")
        self.ok("broker", "approve", "--index", 1, "--reply", "Yes, 55 RELIANCE", "--now", NOW)
        self.ok("broker", "paper", "--index", 1, "--now", NOW)
        pf = load("portfolio.json")
        self.assertEqual(pf["positions"]["RELIANCE"]["qty"], 55)
        code, out = helpers.run("broker", "paper", "--index", 1, "--now", NOW)
        self.assertNotEqual(code, 0, "one yes, one fill")

        # the same order again is a duplicate
        code, out = helpers.run("risk", "--now", "2026-12-11 09:45", "--no-write")
        self.assertEqual(code, 1)
        self.assertIn("duplicate", out)

        # 7. alerts: the stop rang at 10:50, the flat-by reminder after 15:10
        self.ok("alerts", "add", "--from-plan", "--now", NOW)
        out = self.ok("alerts", "check", "--offline", REL, "--now", "2026-12-11 13:00")
        self.assertIn("STOP", out)
        self.assertIn("10:50", out)
        out = self.ok("alerts", "check", "--offline", REL, "--now", "2026-12-11 15:11")
        self.assertIn("flat by", out.lower())

        # the exit: a sell that only closes the position is never blocked by day limits
        self.ok("broker", "fill", "--symbol", "RELIANCE", "--side", "sell", "--qty", 55, "--price", 1276.4,
                "--now", "2026-12-11 10:51")
        self.assertNotIn("RELIANCE", load("portfolio.json")["positions"])


class Refusals(unittest.TestCase):
    def setUp(self):
        helpers.fresh_workdir()
        code, out = helpers.run("entry", "check", "RELIANCE", "--offline", REL, "--now", NOW, "--write")
        self.assertEqual(code, 0, out)

    def test_stop_too_tight(self):
        code, out = helpers.run("exit", "plan", "--stop", "price:1284", "--now", NOW)
        self.assertNotEqual(code, 0)
        self.assertIn("tight", out)

    def test_stop_above_entry(self):
        code, out = helpers.run("exit", "plan", "--stop", "price:1290", "--now", NOW)
        self.assertNotEqual(code, 0)

    def test_other_stops(self):
        code, out = helpers.run("exit", "plan", "--stop", "or-low", "--target", "1R", "--now", NOW, "--json")
        self.assertEqual(code, 0, out)
        p = json.loads(out)
        self.assertEqual((p["stop"], p["target"]), (1269.0, 1299.2))

    def test_plan_for_another_day(self):
        self.assertEqual(helpers.run("exit", "plan", "--now", NOW, "--write")[0], 0)
        code, out = helpers.run("budget", "--now", "2026-12-14 09:41")
        self.assertNotEqual(code, 0)


class Crude(unittest.TestCase):
    def setUp(self):
        helpers.fresh_workdir()

    def test_full_lot_refused(self):
        code, out = helpers.run("entry", "check", "CRUDEOIL", "--offline", CRUDE, "--now", "2026-12-15 10:00", "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("TRIGGERED", out)
        code, out = helpers.run("exit", "plan", "--target", "1R", "--now", "2026-12-15 10:00", "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("per BBL", out)
        code, out = helpers.run("budget", "--now", "2026-12-15 10:00", "--write")
        self.assertNotEqual(code, 0, out)

    def test_mini_in_lots(self):
        code, out = helpers.run("exit", "plan", "--symbol", "MCX:CRUDEOILM", "--entry", 7131, "--or-high", 7130,
                                "--or-low", 7100, "--entry-time", "09:55", "--stop", "price:7115", "--target", "1R",
                                "--now", "2026-12-15 10:00", "--write")
        self.assertEqual(code, 0, out)
        code, out = helpers.run("budget", "--now", "2026-12-15 10:00", "--write")
        self.assertEqual(code, 0, out)
        o = load("orders.json")["orders"][0]
        self.assertEqual((o["segment"], o["qty"]), ("MCX", 2))
        self.assertTrue(o["kite"]["tradingsymbol"].startswith("CRUDEOILM"))
        self.assertEqual(o["kite"]["exchange"], "MCX")
        code, out = helpers.run("risk", "--now", "2026-12-15 10:00")
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
