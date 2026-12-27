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
import importer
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


PASTED = """91mobiles
Home
vivo T9 Pro Price in India
₹12,345
RAM\t8 GB
Similar phones\t6 GB\t12 GB
AnTuTu Score
1,167,242
Chipset
Qualcomm Snapdragon 7s Gen 4 SM7635-AC
RAM Type: LPDDR4X
Internal Memory 256 GB
Storage Type\tUFS 3.1
Capacity\t9020 mAh
Type\tLi-ion
Quick Charging\tYes, Fast, 90W
Display Type\tAMOLED (Flat)
Primary Camera\t50 MP f/1.79, Wide Angle, Sony IMX882, OIS
Operating System\tAndroid v16
Wi-Fi\tYes, Wi-Fi 6 (802.11 a/b/g/n/ac/ax), MIMO
Bluetooth\tYes, v5.2
Water Resistance\tYes, IP68, IP69
NFC\tNo
RAM\t12 GB
"""


class Import(unittest.TestCase):
    URL91 = "https://www.91mobiles.com/vivo-t9-pro-price-in-india"

    def setUp(self):
        self.s = Store(":memory:")
        self.addCleanup(self.s.close)
        self.api = app.Api(self.s, app.Checker(self.s, pause=0))
        self.addCleanup(setattr, fetchers, "fetch", fetchers.fetch)

    def serve(self, page, url=None):
        fetchers.fetch = lambda u: (url or u, page)

    def flipkart(self, title="vivo T9 Pro 5G (Black, 256 GB) (8 GB RAM)", ram="8 GB", price=40000):
        cell = lambda k, v: '"label_1":{"value":{"text":["%s"]}},"label_0":{"value":{"text":"%s"}}' % (v, k)
        self.serve(f'<title>{title}</title><script type="application/ld+json">{{"@type":"Product","name":"{title}","offers":{{"price":{price},"availability":"InStock"}}}}</script>'
                   + cell("RAM", ram) + cell("Internal Storage", "256 GB") + cell("RAM Type", "LPDDR4X") + cell("Wi-Fi Version", "Wi-Fi 6"))
        return self.api.import_page({"url": "Look at this https://www.flipkart.com/vivo-t9/p/itm1?pid=MOB1&lid=2"})

    def test_pasted_text(self):
        s = importer.read_text(PASTED, self.URL91)
        self.assertEqual(s["name"], "vivo T9 Pro")
        self.assertEqual(s["specs"], {"antutu": 1167242, "processor": "Snapdragon 7s Gen 4", "ram_gb": 8, "ram_type": "LPDDR4X", "storage_gb": 256,
                         "storage_type": "UFS 3.1", "battery_mah": 9020, "battery_type": "Lithium-ion", "charging_w": 90, "display_type": "AMOLED",
                         "display_shape": "Flat", "main_sensor": "Sony IMX882", "ois": True, "android": 16, "ip": "IP68 / IP69", "wifi": 6, "bluetooth": "5.2", "nfc": False})
        self.assertIsNone(s["price"])

    def test_unclear_values_are_left_out(self):
        got = importer.specs_from_pairs([("RAM", "8 GB / 12 GB"), ("Primary Camera", "50 MP + 8 MP Sony IMX355"), ("OS", "Android v15"),
                                         ("Wi-Fi", "Yes"), ("Display", "6.83 inches"), ("OIS", "Depends"), ("AnTuTu", "N/A")])
        self.assertEqual(got, {})

    def test_flipkart_link(self):
        out = self.flipkart()
        p = self.s.view(out["id"])
        self.assertEqual((p["name"], p["price"], p["in_stock"], p["verdict"]), ("vivo T9 Pro", 40000, True, "check"))
        self.assertEqual(p["offers"][0]["url"], "https://www.flipkart.com/vivo-t9/p/itm1?pid=MOB1")
        self.assertEqual(self.flipkart()["is_new"], False)
        self.assertEqual(len(self.s.view(out["id"])["offers"]), 1)

    def test_other_variant_gets_its_own_entry(self):
        self.flipkart()
        out = self.flipkart("vivo T9 Pro 5G (Black, 256 GB) (12 GB RAM)", "12 GB", 50000)
        self.assertEqual(out["name"], "vivo T9 Pro (12 GB / 256 GB)")
        self.assertEqual(self.s.view("vivo-t9-pro")["price"], 40000)

    def test_existing_specs_win_and_differences_are_reported(self):
        self.serve(PASTED)
        out = self.api.import_page({"text": PASTED.replace("T9", "T5").replace("Flat", "Curved"), "url": "https://www.91mobiles.com/vivo-t5-pro-price-in-india"})
        self.assertEqual((out["id"], out["is_new"], out["differs"]), ("vivo-t5-pro", False, ["display_shape"]))
        self.assertEqual(self.s.view("vivo-t5-pro")["specs"]["display_shape"]["value"], "Flat")

    def test_one_alert_per_import(self):
        self.api.import_page({"text": PASTED + "OS Updates\t3 years", "url": self.URL91})
        self.flipkart()
        self.assertEqual([a["kind"] for a in self.s.q("SELECT kind FROM alerts")], ["match"])

    def test_refused_site_asks_for_text(self):
        def refuse(url):
            raise fetchers.FetchError("The site refused the request (HTTP 403)")
        fetchers.fetch = refuse
        before = len(self.s.views())
        self.assertIn("403", self.api.import_page({"url": self.URL91})["blocked"])
        self.assertEqual(len(self.s.views()), before)

    def test_bad_imports(self):
        for data in ({}, {"url": "https://example.com/x"}, {"text": "hello"}, {"text": PASTED.replace("vivo", "Redmi")},
                     {"text": "nothing useful", "name": "vivo X"}):
            with self.assertRaises(app.BadRequest):
                self.api.import_page(data)

    def test_91mobiles_is_not_polled(self):
        self.assertFalse(app.Checker(self.s).due({"shop": "91mobiles", "tried_at": None, "checked_at": None}, True))

    def test_links_stay_on_known_sites(self):
        self.assertEqual(importer.clean_link("https://www.amazon.in/Some-Phone/dp/B0GRB3FBBB?tag=x"), "https://www.amazon.in/dp/B0GRB3FBBB")
        self.assertIsNone(importer.clean_link("https://www.amazon.in/s?k=vivo"))
        self.assertIsNotNone(importer.find_link("Phone https://amzn.in/d/abc123"))
        with self.assertRaises(fetchers.FetchError):
            fetchers._StayOnKnownSites().redirect_request(None, None, 302, "", {}, "http://127.0.0.1:5000/")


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

    def test_import_accepts_a_long_page(self):
        code, body = self.call("/api/import", {"text": PASTED + "filler line\n" * 20000})
        self.assertEqual((code, json.loads(body)["id"]), (200, "vivo-t9-pro"))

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
