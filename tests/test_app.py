import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import app
import fetchers
import rules
from store import Store, money, now

GOOD = {"antutu": 1_000_001, "ram_gb": 8, "ram_type": "LPDDR4X", "storage_gb": 256, "storage_type": "UFS 3.1",
        "battery_mah": 6000, "battery_type": "Lithium-ion", "charging_w": 33, "display_type": "AMOLED",
        "display_shape": "Flat", "main_sensor": "Sony IMX882", "ois": True, "android": 16, "os_updates": 3,
        "ip": "IP67", "wifi": 6, "bluetooth": "5.2"}


def verdict(price=45000, stock=True, brand="vivo", **change):
    return rules.verdict(brand, rules.check({**GOOD, **change}, price, stock))


class Rules(unittest.TestCase):
    def test_exact_limits_pass(self):
        self.assertEqual(verdict(), "match")

    def test_just_outside_each_limit_fails(self):
        for change in ({"antutu": 1_000_000}, {"ram_gb": 6}, {"ram_type": "LPDDR4"}, {"storage_gb": 128}, {"storage_type": "UFS 2.2"},
                       {"battery_mah": 5999}, {"display_type": "LCD"}, {"display_shape": "Curved"}, {"main_sensor": "Samsung HP5"},
                       {"ois": False}, {"android": 15}, {"os_updates": 2}, {"ip": "IP65"}, {"ip": "IP58"}, {"wifi": 5}, {"bluetooth": "5.1"}):
            self.assertEqual(verdict(**change), "reject", change)
        self.assertEqual(verdict(price=45001), "reject")
        self.assertEqual(verdict(stock=False), "reject")
        self.assertEqual(verdict(brand="Redmi"), "reject")

    def test_missing_specs_are_never_guessed(self):
        for key in GOOD:
            self.assertEqual(verdict(**{key: None}), "check", key)
        self.assertEqual(verdict(price=None), "check")
        self.assertEqual(verdict(stock=None), "check")

    def test_antutu_weighs_most(self):
        _, parts = rules.score("vivo", GOOD)
        self.assertEqual(max(parts, key=lambda p: p["max"])["label"], "AnTuTu")
        self.assertEqual(sum(p["max"] for p in parts), 100)

    def test_sony_sensor_names(self):
        for name in ("Sony IMX882", "IMX890", "LYT-700", "Sony LYTIA-600"):
            self.assertEqual(verdict(main_sensor=name), "match", name)
        for name in ("OmniVision OV50D40", "Samsung HP5", "OV50E"):
            self.assertEqual(verdict(main_sensor=name), "reject", name)

    def test_water_rating(self):
        self.assertEqual(rules.water_digit("IP66 / IP68 / IP69K"), 9)


class Prices(unittest.TestCase):
    def setUp(self):
        self.s = Store(":memory:")
        self.addCleanup(self.s.close)
        self.offer = self.s.q("SELECT id FROM offers WHERE phone_id='oneplus-nord-6'")[0]["id"]

    def test_seed_agrees_with_spec_file(self):
        for pid in ("oneplus-nord-6", "vivo-t5-pro"):
            failed = [r["key"] for r in self.s.view(pid)["rules"] if r["status"] != "pass"]
            self.assertEqual(failed, ["price"], pid)

    def test_drop_into_budget_alerts_once(self):
        self.assertEqual(len(self.s.record_price(self.offer, 44999, True)), 1)
        self.assertEqual(self.s.view("oneplus-nord-6")["verdict"], "match")
        self.assertEqual(self.s.record_price(self.offer, 44999, True), [])

    def test_small_drop_and_rise(self):
        self.assertIn("₹1,000", self.s.record_price(self.offer, 45999, True)[0])
        self.assertEqual(self.s.record_price(self.offer, 47999, True), [])

    def test_sold_out_never_matches_or_alerts(self):
        self.assertEqual(self.s.record_price(self.offer, 40000, False), [])
        self.assertEqual(self.s.view("oneplus-nord-6")["verdict"], "reject")

    def test_old_stock_check_is_not_trusted(self):
        self.s.record_price(self.offer, 44000, True)
        self.s.x("UPDATE offers SET checked_at=?", (now() - timedelta(days=5)).isoformat())
        self.assertEqual(self.s.view("oneplus-nord-6")["verdict"], "check")

    def test_failed_check_keeps_price(self):
        real, fetchers.read_offer = fetchers.read_offer, lambda *a: (_ for _ in ()).throw(fetchers.FetchError("blocked"))
        try:
            out = app.Checker(self.s, pause=0).check_prices(force=True)
        finally:
            fetchers.read_offer = real
        self.assertEqual(out["checked"], 0)
        p = self.s.view("oneplus-nord-6")
        self.assertEqual((p["price"], p["offers"][0]["error"]), (46999, "blocked"))

    def test_new_phones_are_filed(self):
        c = app.Checker(self.s, pause=0)
        got = {"specs": GOOD, "price": 40000, "in_stock": True, "preorder": False, "url": "https://www.smartprix.com/mobiles/x"}
        self.assertEqual(c.examine("vivogood", "vivo Good", got), 1)
        self.assertEqual(self.s.view("vivo-good")["verdict"], "match")
        self.assertEqual(self.s.q("SELECT text FROM alerts")[0]["text"], "vivo Good now passes every must-have rule at ₹40,000.")
        self.assertEqual(c.examine("vivocurve", "vivo Curve", {**got, "specs": {**GOOD, "display_shape": "Curved"}}), 0)
        self.assertEqual(c.examine("vivosoon", "vivo Soon", {**got, "preorder": True}), 0)
        self.assertEqual({f["key"]: f["kind"] for f in self.s.q("SELECT * FROM finds")}, {"vivocurve": "rejected", "vivosoon": "upcoming"})

    def test_hardware_fails_are_rechecked_rarely(self):
        old = (now() - timedelta(days=5)).isoformat()
        look = lambda key, kind="rejected": app.Checker.look_again({"at": old, "kind": kind, "reasons": json.dumps([{"key": key}])})
        self.assertEqual((look("price"), look("display_shape"), look("display_shape", "upcoming")), (True, False, True))

    def test_confirmed_specs_are_not_overwritten(self):
        self.s.fill_specs("vivo-t5-pro", {"display_shape": "Curved", "nfc": False}, "https://x")
        specs = self.s.raw("vivo-t5-pro")["specs"]
        self.assertEqual((specs["display_shape"]["value"], specs["nfc"]["value"]), ("Flat", False))

    def test_money_and_sale_dates(self):
        self.assertEqual((money(45000), money(1145999)), ("₹45,000", "₹11,45,999"))
        self.assertIsNone(app.active_sale(date(2026, 12, 31)))
        self.assertEqual(app.active_sale(date(2027, 1, 6))["name"], "New Year sales")


class Pages(unittest.TestCase):
    def test_variant(self):
        self.assertEqual(fetchers.variant_in("vivo T5 Pro 5G (Black, 256 GB) (8 GB RAM)"), (8, 256))
        self.assertEqual(fetchers.variant_in("OnePlus Nord 6 | 8GB RAM + 256GB"), (8, 256))
        self.assertEqual(fetchers.variant_in("OnePlus Nord 6"), (None, None))

    def test_schema_offer(self):
        page = '<script type="application/ld+json">[{"@type":"Product","name":"vivo T5 Pro (8 GB RAM, 256 GB)","offers":{"price":46999,"availability":"https://schema.org/InStock"}}]</script>'
        self.assertEqual(fetchers.read_schema(page)["price"], 46999)
        self.assertTrue(fetchers.read_schema(page)["in_stock"])

    def test_amazon_ignores_other_prices(self):
        page = '<span class="a-price-whole">99</span><span id="productTitle"> OnePlus Nord 6 </span><div id="corePriceDisplay_desktop_feature_div"><span class="a-price-whole">46,999<span></div><div id="availability"><span>In stock</span></div>'
        self.assertEqual(fetchers.read_amazon(page), {"title": "OnePlus Nord 6", "price": 46999, "in_stock": True})

    TABLE = """<div class="sm-fullspecs-grp"><div class="title">Display</div><table><tr><td class="title">Type</td><td>Color AMOLED Screen</td></tr>
      <tr><td class="title">Curved Display</td><td><svg style="fill:red;"></svg><span>No</span></td></tr></table></div>
      <div class="sm-fullspecs-grp"><div class="title">Memory</div><table><tr><td class="title">RAM</td><td>8 GB</td></tr>
      <tr><td class="title">Storage</td><td>256 GB</td></tr><tr><td class="title">RAM Type</td><td>LPDDR5X Ultra</td></tr></table></div>
      <div class="sm-fullspecs-grp"><div class="title">Battery</div><table><tr><td class="title">Size</td><td>9,000 mAh, Si/C</td></tr></table></div>
      <div class="sm-fullspecs-grp"><div class="title">Rest</div><table><tr><td class="title">OS</td><td>Android v15</td></tr>
      <tr><td class="title">Rear Camera</td><td>50 MP ƒ/1.8 (Main) 50 MP ƒ/2.7 (Telephoto) Sensor: Sony IMX882, OIS</td></tr>
      <tr><td class="title">Wifi Version</td><td>Wi-Fi 2.4G/5G, 802.11 a/b/g/n</td></tr></table></div>"""

    def test_spec_table(self):
        s = fetchers.read_specs(self.TABLE)
        self.assertEqual((s["display_type"], s["display_shape"], s["ram_type"]), ("AMOLED", "Flat", "LPDDR5X"))
        self.assertEqual((s["battery_mah"], s["battery_type"], s["storage_gb"]), (9000, "Silicon-carbon", 256))

    def test_unclear_specs_are_left_out(self):
        s = fetchers.read_specs(self.TABLE)
        # Android 15 may have been updated, the Sony sensor is on the zoom camera, and 5G is a band.
        for key in ("android", "main_sensor", "ois", "wifi", "antutu"):
            self.assertNotIn(key, s)

    def test_names(self):
        self.assertEqual(fetchers.family("Vivo T5 Pro 5G (8GB RAM + 256GB)"), fetchers.family("vivo T5 Pro"))
        self.assertNotEqual(fetchers.family("Realme 16 Pro+"), fetchers.family("Realme 16 Pro"))
        self.assertEqual(fetchers.tidy_name("Vivo T5 Pro 5G (8GB RAM + 256GB)"), "vivo T5 Pro")

    def test_wrong_variant_is_refused(self):
        page = '<title>vivo T5 Pro 5G (256 GB Storage, 12 GB RAM)</title><script type="application/ld+json">{"@type":"Product","name":"vivo T5 Pro (Black, 256 GB)","offers":{"price":40000,"availability":"InStock"}}</script>'
        real, fetchers.get = fetchers.get, lambda url: page
        try:
            with self.assertRaises(fetchers.FetchError):
                fetchers.read_offer("https://www.flipkart.com/x", 8, 256)
            self.assertEqual(fetchers.read_offer("https://www.flipkart.com/x", 12, 256)["price"], 40000)
        finally:
            fetchers.get = real

    def test_guessed_launch_price_is_not_a_price(self):
        page = '<script type="application/ld+json">{"@type":"Product","name":"iQOO 16s","offers":{"price":44000,"availability":"http://schema.org/PreOrder"}}</script>'
        real, fetchers.get = fetchers.get, lambda url: page
        try:
            got = fetchers.read_offer("https://www.smartprix.com/mobiles/x", 8, 256)
        finally:
            fetchers.get = real
        self.assertEqual((got["price"], got["in_stock"]), (None, None))

    def test_shop_links(self):
        self.assertEqual(fetchers.shop_for("https://www.amazon.in/dp/X"), "Amazon")
        for bad in ("http://www.amazon.in/dp/X", "https://amazon.in.evil.com/", "https://localhost/", "javascript:alert(1)"):
            self.assertIsNone(fetchers.shop_for(bad))


class Server(unittest.TestCase):
    def setUp(self):
        s = Store(":memory:")
        self.addCleanup(s.close)
        self.srv = app.make_server(app.Api(s, app.Checker(s)), 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def call(self, path, data=None, **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_port}{path}", headers={"Content-Type": "application/json", **headers},
                                     data=None if data is None else json.dumps(data).encode())
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def test_pages_and_guards(self):
        self.assertEqual(self.call("/")[0], 200)
        self.assertEqual(self.call("/../app.py")[0], 404)
        self.assertEqual(self.call("/api/state", Host="evil.com")[0], 403)
        self.assertEqual(self.call("/api/seen", {}, **{"Content-Type": "text/plain"})[0], 415)

    def test_add_edit_offer(self):
        self.assertEqual(self.call("/api/add", {"name": "Poco F9"})[0], 400)
        self.assertEqual(self.call("/api/add", {"name": "vivo Test"})[0], 200)
        self.assertEqual(self.call("/api/edit", {"id": "vivo-test", "specs": GOOD})[0], 200)
        self.assertEqual(self.call("/api/edit", {"id": "vivo-test", "specs": {"ois": "yes"}})[0], 400)
        self.assertEqual(self.call("/api/offer", {"id": "vivo-test", "url": "https://www.amazon.in/dp/X", "price": 45000, "in_stock": True})[0], 200)
        state = json.loads(self.call("/api/state")[1])
        self.assertEqual(next(p for p in state["phones"] if p["id"] == "vivo-test")["verdict"], "match")
        self.assertEqual(state["alerts"][0]["kind"], "match")


if __name__ == "__main__":
    unittest.main()
