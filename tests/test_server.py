"""Control values from the PaintBid app's own tests (test/calc_test.dart) and the published examples they cite, through
the MCP client the way ChatGPT or Claude would call the tools.  Run: python -m unittest discover tests"""
import asyncio
import unittest

from paintbid_mcp import core as c


def call(tool, args):
    from mcp import Client

    from paintbid_mcp import server

    async def run():
        async with Client(server.server) as client:
            return await client.call_tool(tool, args)

    r = asyncio.run(run())
    return (not r.is_error, r.structured_content if not r.is_error else r.content[0].text)


def plain_job(**kw):
    """calc_test.dart's _job: no waste and no prep, so the numbers can be checked by hand."""
    return c.Job(waste=0, prep_hours=0, **kw)


class Core(unittest.TestCase):
    def test_gallons(self):
        # 'gallons: area × coats / coverage, plus waste'
        self.assertEqual(c.gallons(700, 350), 2)
        self.assertAlmostEqual(c.gallons(700, 350, 0.1), 2.2, places=9)
        self.assertEqual(c.gallons(0, 350), 0)
        self.assertEqual(c.gallons(100, 0), 0)

    def test_buy_plan(self):
        # 'buy plan' group: a pail beats five cans; 1 pail + 3 cans ($354) beats 2 pails ($420); exact 6 gal.
        p = c.presets(False)["walls"]
        self.assertEqual((c.buy(4.2, p).big, c.buy(4.2, p).small, c.buy(4.2, p).cost), (1, 0, 210))
        plan = c.buy(7.4, p)
        self.assertEqual((plan.big, plan.small, plan.cost, plan.gallons), (1, 3, 354, 8))
        self.assertEqual(c.buy(0.6, p).small, 1)
        self.assertEqual((c.buy(6, p).big, c.buy(6, p).small), (1, 1))
        free = c.Paint("x", "x", "walls", 350)
        self.assertEqual((c.buy(7.4, free).big, c.buy(7.4, free).small), (1, 3))
        self.assertEqual(c.buy(10, free).big, 2)
        pails = c.Paint("x", "x", "walls", 350, small_gal=0, big_price=200)
        self.assertEqual(c.buy(5.01, pails).big, 2)

    def test_bedroom_12x15(self):
        # '12 × 15 × 8 bedroom': 54 ft × 8 = 432 ft² less a 21 ft² door and a 12 ft² window = 399; baseboard 51 lf.
        r = plain_job().measure(c.Area(length=12, width=15, height=8, doors=1, windows=1))
        self.assertEqual((r.wall_sqft, r.ceiling_sqft, r.running_trim_lf, r.casing_lf), (399, 180, 51, 0))

    def test_doors_windows_trim(self):
        # 'doors and windows: casing and slabs go to trim paint'
        r = plain_job().measure(c.Area(baseboard=False, ceiling=False, walls=False, doors=2, paint_doors=True,
                                       windows=3, paint_windows=True))
        self.assertEqual(r.casing_lf, 2 * 17 + 3 * 14)
        self.assertEqual(r.door_slab_sqft, 42)
        self.assertAlmostEqual(r.gallons["trim"], (76 * 0.5 + 42) * 2 / 350, places=9)
        self.assertAlmostEqual(r.hours, (2 * 0.75 + 3 * 0.25) * 2, places=9)

    def test_paintscout_bedroom_hours(self):
        # 'PaintScout bedroom': per-coat rates give the published two-coat example, 432/85 + 180/60 + 54/25 + 1 + 1.5 h.
        job = c.Job(waste=0, prep_hours=0, door_sqft=0, window_sqft=0, door_width=0, areas=[
            c.Area(length=12, width=15, ceiling_coats=2, doors=1, paint_doors=True, windows=2, paint_windows=True)])
        self.assertAlmostEqual(c.Estimate(job).hours, 432 / 85 + 180 / 60 + 54 / 25 + 1 + 1.5, places=9)

    def test_costs_add_up(self):
        # 'costs add up to the bid' and 'margins past 90% are scaled down together'
        job = c.Job(areas=[c.Area(length=12, width=14, doors=1, windows=2), c.Area(name="Hall", length=4, width=15)])
        e = c.Estimate(job)
        self.assertAlmostEqual(e.direct_cost, e.paint_cost * 1.15 + e.hours * 32, places=6)
        self.assertAlmostEqual(e.bid, e.direct_cost / 0.65, places=6)
        self.assertAlmostEqual(e.direct_cost + e.overhead_amount + e.profit_amount, e.bid, places=6)
        self.assertAlmostEqual(sum(e.area_prices), e.bid, places=6)
        self.assertAlmostEqual(e.days, e.hours / 16, places=9)
        capped = c.Estimate(c.Job(overhead=0.5, profit=0.5, areas=[c.Area()]))
        self.assertTrue(capped.margin_capped)
        self.assertAlmostEqual(capped.bid, capped.direct_cost / 0.1, places=6)

    def test_round_up_and_options(self):
        # 'round the total up to $50'
        self.assertEqual(c.round_up(4373.2, 50), 4400)
        self.assertEqual(c.round_up(4400.3, 50), 4400)
        self.assertEqual(c.round_up(4401, 50), 4450)
        self.assertEqual(c.round_to_total([1.6, 1.5, 1.9], 5), [2, 1, 2])
        areas = [c.Area(length=12, width=14, doors=1, windows=2), c.Area(name="Hall", length=4, width=15),
                 c.Area(name="Closet", length=4, width=3, optional=True)]
        exact = c.Estimate(c.Job(areas=areas))
        e = c.Estimate(c.Job(areas=areas, round_bid_to=50))
        self.assertEqual(e.bid % 50, 0)
        self.assertAlmostEqual(e.profit_amount, exact.profit_amount + e.bid - e.exact_bid, places=9)
        prices = e.quoted_prices
        self.assertEqual(prices[0] + prices[1], round(e.bid))
        self.assertEqual(prices[2] % 50, 0)
        self.assertGreater(prices[2], 0)
        self.assertEqual(e.bid_with_options, e.bid + prices[2])


class Tools(unittest.TestCase):
    def test_housecall_pro_walls(self):
        # Housecall Pro worked example: walls 10×12 + 10×10 ft less a window and a door = 187 ft², ceiling 120 ft²
        # → 307 ft² (calc_test.dart 'checked against a published worked example').
        ok, r = call("calculate_paint_gallons", {"waste_percent": 0, "areas": [
            {"kind": "wall", "length": 22, "height": 10, "doors": 1, "windows": 1},
            {"kind": "room", "length": 12, "width": 10, "height": 10, "walls": False, "doors": 0, "windows": 0}]})
        self.assertTrue(ok, r)
        self.assertEqual(r["areas"][0]["wall_area"], 187)
        self.assertEqual(r["areas"][1]["ceiling_area"], 120)
        self.assertEqual(r["wall_area"] + r["ceiling_area"], 307)
        self.assertIn("utm_source=mcp", r["more"]["google_play"])

    def test_gallons_with_waste_and_containers(self):
        # Two 12×12×8 rooms, walls only, one coat: 768 ft² ÷ 350 = 2.19 gal ('paint totals are summed per product');
        # with 10 % waste 2.41 gal → 3 cans (least left over without prices).
        ok, r = call("calculate_paint_gallons", {"areas": [
            {"length": 12, "width": 12, "ceiling": False, "baseboard": False, "doors": 0, "windows": 0,
             "wall_coats": 1, "qty": 2}]})
        self.assertTrue(ok, r)
        walls = r["products"][0]
        self.assertAlmostEqual(walls["amount_needed"], round(768 / 350 * 1.1, 2), places=6)
        self.assertEqual((walls["pails"], walls["cans"]), (0, 3))

    def test_metric_room(self):
        # 4 × 3.5 × 2.5 m room, 1 door, 1 window, 2 coats at 8.6 m²/L (≈ 350 ft²/gal) with 10 % waste.
        ok, r = call("calculate_paint_gallons", {"unit_system": "metric", "areas": [
            {"length": 4, "width": 3.5, "height": 2.5, "ceiling": False, "baseboard": False}]})
        self.assertTrue(ok, r)
        wall_m2 = 15 * 2.5 - (21 + 12) * c.FT2
        self.assertAlmostEqual(r["areas"][0]["wall_area"], round(wall_m2, 2), places=6)
        litres = wall_m2 * 2 / (350 * c.COVERAGE) * 1.1
        self.assertAlmostEqual(r["total_paint"], round(litres, 2), places=6)
        self.assertEqual(r["units"]["volume"], "L")

    def test_estimate_matches_core(self):
        ok, r = call("estimate_painting_job", {"areas": [
            {"name": "Kitchen", "length": 12, "width": 14, "doors": 1, "windows": 2},
            {"name": "Hall", "length": 4, "width": 15},
            {"name": "Cabinets", "kind": "cabinets", "cabinet_doors": 10, "cabinet_drawers": 4}]})
        self.assertTrue(ok, r)
        e = c.Estimate(c.Job(areas=[c.Area(length=12, width=14, doors=1, windows=2), c.Area(length=4, width=15)]))
        self.assertAlmostEqual(r["bid"], round(e.bid + 1200, 2), places=6)
        self.assertEqual(r["cabinets_price"], 1200)
        self.assertAlmostEqual(r["labor_hours"], round(e.hours, 2), places=6)
        self.assertAlmostEqual(sum(a["price"] for a in r["areas"]), r["bid"], delta=0.03)
        self.assertTrue(any("sample" in w for w in r["warnings"]))

    def test_exterior(self):
        # 160 ft perimeter, 2 stories of 9 ft, 1 door 1 window: walls 2880 − 33 ft², soffits 160 × 1.5 = 240 ft².
        ok, r = call("estimate_painting_job", {"labor_cost_per_hour": 30, "areas": [
            {"kind": "exterior", "length": 160, "stories": 2}]})
        self.assertTrue(ok, r)
        a = r["areas"][0]
        self.assertEqual((a["wall_area"], a["ceiling_area"], a["trim_length"]), (2847, 240, 160))
        self.assertEqual([p["use"] for p in r["products"]], ["exterior"])

    def test_purchase(self):
        ok, r = call("plan_paint_purchase", {"amount_needed": 7.4, "pail_price": 210, "can_price": 48})
        self.assertTrue(ok, r)
        self.assertEqual((r["pails"], r["cans"], r["cost"]), (1, 3, 354))
        ok, r = call("plan_paint_purchase", {"amount_needed": 12, "unit_system": "metric"})
        self.assertTrue(ok, r)
        self.assertEqual((r["pails"], r["cans"]), (1, 1))

    def test_bid_margin_not_markup(self):
        ok, r = call("price_painting_bid", {"material_cost": 356.5, "labor_hours": 20, "labor_cost_per_hour": 32,
                                            "round_up_to": 50})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["exact_bid"], round(996.5 / 0.65, 2), places=6)
        self.assertEqual(r["bid"], 1550)
        self.assertAlmostEqual(r["markup_percent"], 53.85, places=2)
        self.assertAlmostEqual(r["direct_cost"] + r["overhead_amount"] + r["profit_amount"], r["bid"], delta=0.02)

    def test_limits(self):
        room = {"length": 12, "width": 12}
        for args in ({"areas": []}, {"areas": [{"length": float("inf"), "width": 12}]},
                     {"areas": [{"length": float("nan"), "width": 12}]}, {"areas": [{"length": 1e12, "width": 12}]},
                     {"areas": [room] * 51}, {"areas": [room], "waste_percent": 500},
                     {"areas": [{**room, "name": "x" * 500}]}):
            ok, _ = call("calculate_paint_gallons", args)
            self.assertFalse(ok, str(args)[:80])
        ok, msg = call("calculate_paint_gallons", {"areas": [{"width": 12}]})
        self.assertFalse(ok)
        self.assertIn("length", msg)  # the reason reaches the model, not just "Error executing tool"
        ok, msg = call("calculate_paint_gallons", {"areas": [{"kind": "cabinets", "cabinet_doors": 4}]})
        self.assertFalse(ok)
        self.assertIn("estimate_painting_job", msg)
        for args in ({"amount_needed": 0}, {"amount_needed": float("inf")}, {"amount_needed": 5, "pail_size": 0,
                                                                              "can_size": 0}):
            ok, _ = call("plan_paint_purchase", args)
            self.assertFalse(ok, args)
        ok, _ = call("price_painting_bid", {"material_cost": 0})
        self.assertFalse(ok)
        ok, _ = call("estimate_painting_job", {"areas": [room], "currency": "x" * 50})
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
