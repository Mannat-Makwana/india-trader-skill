"""india-core: the IST clock, NSE/MCX sessions, rupee formatting, ticks,
Zerodha charges and instrument lookup."""

import datetime as dt
import unittest

import helpers  # noqa: F401  (sets up the workdir and sys.path)
import indiacore as m


class Sessions(unittest.TestCase):
    def setUp(self):
        helpers.fresh_workdir()

    def test_normal_day(self):
        s = m.session("NSE", dt.date(2026, 12, 11))
        self.assertEqual(s["kind"], "normal")
        self.assertEqual((s["open"], s["close"]), ("09:15", "15:30"))

    def test_weekend_closed(self):
        self.assertEqual(m.session("NSE", dt.date(2026, 12, 12))["kind"], "closed")
        self.assertEqual(m.session("MCX", dt.date(2026, 12, 13))["kind"], "closed")

    def test_nse_holiday_mcx_evening_only(self):
        # Diwali Laxmi Pujan 2026-11-08 is a Sunday; 2026-10-20 (Dussehra) and 2026-11-10 are NSE holidays
        for day in (dt.date(2026, 10, 20), dt.date(2026, 11, 10)):
            self.assertEqual(m.session("NSE", day)["kind"], "closed")
            s = m.session("MCX", day)
            self.assertEqual(s["kind"], "evening")
            self.assertEqual(s["open"], "17:00")

    def test_both_closed_on_christmas(self):
        self.assertEqual(m.session("NSE", dt.date(2026, 12, 25))["kind"], "closed")
        self.assertEqual(m.session("MCX", dt.date(2026, 12, 25))["kind"], "closed")

    def test_mcx_close_moves_with_us_dst(self):
        self.assertEqual(m.session("MCX", dt.date(2026, 10, 30))["close"], "23:30")
        self.assertEqual(m.session("MCX", dt.date(2026, 11, 2))["close"], "23:55")
        self.assertTrue(m.us_dst(dt.date(2026, 10, 30)))
        self.assertFalse(m.us_dst(dt.date(2026, 11, 2)))

    def test_unloaded_year_warns(self):
        s = m.session("NSE", dt.date(2027, 3, 3))
        self.assertEqual(s["kind"], "normal")
        self.assertIn("2027", s.get("note") or "")

    def test_parse_ist_ignores_machine_zone(self):
        d = m.parse_ist("2026-12-11 09:41")
        self.assertEqual(d.utcoffset(), dt.timedelta(hours=5, minutes=30))
        self.assertEqual(m.clock(d), "09:41")


class Numbers(unittest.TestCase):
    def test_indian_grouping(self):
        self.assertEqual(m.inr(12345678.5), "₹1,23,45,678.50")
        self.assertEqual(m.inr(70625.5), "₹70,625.50")
        self.assertEqual(m.inr(999), "₹999.00")
        self.assertEqual(m.inr(-1500), "-₹1,500.00")

    def test_ticks(self):
        self.assertEqual(float(m.to_tick(1276.45, 0.1, "down")), 1276.4)
        self.assertEqual(float(m.to_tick(1276.41, 0.1, "up")), 1276.5)
        self.assertEqual(float(m.to_tick(7115.5, 1, "down")), 7115)
        self.assertEqual(float(m.to_tick(1299.45, 0.1, "half")), 1299.5)

    def test_nse_intraday_charges(self):
        c = m.charges("NSE", 100000, 100000)
        self.assertAlmostEqual(c["total"], 82.68, places=2)
        self.assertEqual(c["brokerage"], 40.0)  # ₹20 cap each side

    def test_mcx_charges(self):
        c = m.charges("MCX", 713100, 714700)
        self.assertGreater(c["total"], 0)
        self.assertAlmostEqual(c["ctt"], round(714700 * 0.0001, 2), places=2)


class Instruments(unittest.TestCase):
    def setUp(self):
        helpers.fresh_workdir()

    def test_nse_symbols(self):
        for s in ("RELIANCE", "NSE:RELIANCE", "M&M", "BAJAJ-AUTO"):
            inst = m.resolve(s, dt.date(2026, 12, 16))
            self.assertEqual(inst["segment"], "NSE")
            self.assertEqual(inst["kite_symbol"], s.replace("NSE:", ""))

    def test_mcx_front_month_rolls_near_expiry(self):
        inst = m.resolve("CRUDEOIL", dt.date(2026, 12, 16))
        self.assertEqual(inst["segment"], "MCX")
        self.assertEqual(inst["point_value"], 100)
        self.assertTrue(inst["kite_symbol"].startswith("CRUDEOIL") and inst["kite_symbol"].endswith("FUT"))
        self.assertGreater(dt.date.fromisoformat(inst["expiry"]), dt.date(2026, 12, 19))

    def test_point_values(self):
        day = dt.date(2026, 12, 16)
        self.assertEqual(m.resolve("GOLDM", day)["point_value"], 10)
        self.assertEqual(m.resolve("NATURALGAS", day)["point_value"], 1250)

    def test_unknown_symbol(self):
        with self.assertRaises(m.TraderError):
            m.resolve("NOTASTOCKXYZ", dt.date(2026, 12, 16))

    def test_fingerprint_changes_with_qty(self):
        o = {"symbol": "RELIANCE", "segment": "NSE", "side": "buy", "qty": 55, "kite": {"quantity": 55}}
        a = m.order_fingerprint(o)
        o["qty"] = 56
        self.assertNotEqual(a, m.order_fingerprint(o))


if __name__ == "__main__":
    unittest.main()
