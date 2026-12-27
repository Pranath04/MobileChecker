#!/usr/bin/env python3
"""Phone Checker: a local website that tracks phones against docs/phone-specifications.md.

    python app.py            open http://localhost:5000
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import fetchers
import importer
import rules
from store import ROOT, Store, now, parse_time

CONFIG = json.loads((ROOT / "data" / "config.json").read_text(encoding="utf-8"))
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/icon.svg": ("icon.svg", "image/svg+xml")}
LISTS = ("watch", "upcoming", "track")

# Specs a person can fill in by hand, and the type each must have.
SPEC_TYPES = {
    "antutu": int, "processor": str, "ram_gb": int, "ram_type": str, "storage_gb": int, "storage_type": str,
    "battery_mah": int, "battery_type": str, "charging_w": int, "display_type": str, "display_shape": str,
    "main_sensor": str, "ois": bool, "android": int, "os_updates": int, "ip": str, "wifi": int, "bluetooth": str,
    "glass": str, "body": str, "front_sensor": str, "nfc": bool, "front_af": bool,
}


MAX_IMPORT = 600_000  # characters of pasted page text


class BadRequest(Exception):
    pass


def active_sale(today=None):
    today = (today or now().date()).isoformat()
    return next((s for s in CONFIG["sales"] if s["start"] <= today <= s["end"]), None)


def notify(texts):
    """Phone notification when Termux:API is installed; the site lists alerts either way."""
    tool = shutil.which("termux-notification")
    for text in texts if tool else []:
        subprocess.run([tool, "--title", "Phone Checker", "--content", text,
                        "--action", "termux-open-url http://localhost:5000"], timeout=15, check=False)


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower().replace("+", " plus")).strip("-")


class Checker:
    """Checks prices and looks for new phones, one request at a time."""

    def __init__(self, store, pause=2):
        self.store, self.pause = store, pause
        self.busy = threading.Lock()
        self.progress = ""

    def due(self, offer, watched):
        hours = CONFIG["sale_check_hours"] if watched and active_sale() else CONFIG["normal_check_hours"]
        if offer["shop"] == "91mobiles":
            return False  # it refuses automatic visits, so only try when a person asks
        last = offer["tried_at"] or offer["checked_at"]
        # Seed dates have no time of day, so they always count as due.
        return not last or "T" not in last or parse_time(last) < now() - timedelta(hours=hours)

    def check_prices(self, force=False, phone_id=None):
        done = failed = 0
        alerts = []
        for o in self.store.q("SELECT o.*, p.list FROM offers o JOIN phones p ON p.id=o.phone_id ORDER BY p.list='watch' DESC, o.id"):
            if phone_id and o["phone_id"] != phone_id:
                continue
            if not force and not self.due(o, o["list"] == "watch"):
                continue
            if done + failed:
                time.sleep(self.pause)
            specs = self.store.raw(o["phone_id"])["specs"]
            try:
                got = fetchers.read_offer(o["url"], *[(specs.get(k) or {}).get("value") for k in ("ram_gb", "storage_gb")])
                self.store.fill_specs(o["phone_id"], got.get("specs") or {}, o["url"])
                alerts += self.store.record_price(o["id"], got["price"], got["in_stock"])
                done += 1
            except Exception as e:  # one broken page must not stop the rest
                self.store.x("UPDATE offers SET tried_at=?, error=? WHERE id=?", now().isoformat(timespec="seconds"), str(e)[:200], o["id"])
                failed += 1
        notify(alerts)
        return {"checked": done, "failed": failed, "alerts": len(alerts)}

    def discover(self):
        """Read the price lists of every accepted brand and check each new phone against the rules."""
        errors, listed = [], {}

        def fetch(url):
            time.sleep(self.pause)
            return fetchers.get(url)

        for i, url in enumerate(fetchers.LIST_URLS):
            self.progress = f"Reading price lists, {i + 1} of {len(fetchers.LIST_URLS)}"
            try:
                for name, link in fetchers.find_listed(fetch(url)):
                    listed.setdefault(fetchers.family(name), (fetchers.tidy_name(name), link))
            except fetchers.FetchError as e:
                errors.append(f"{urlsplit(url).path}: {e}")

        tracked = {fetchers.family(p["name"]) for p in self.store.q("SELECT name FROM phones")}
        done = {f["key"] for f in self.store.q("SELECT * FROM finds") if f["dismissed"] or not self.look_again(f)}
        todo = [(k, *v) for k, v in listed.items() if k not in tracked and k not in done]
        added = 0
        for i, (key, name, url) in enumerate(todo):
            self.progress = f"Checking {name}, {i + 1} of {len(todo)}"
            time.sleep(self.pause)
            try:
                added += self.examine(key, name, fetchers.read_candidate(url, lambda: time.sleep(self.pause)))
            except Exception as e:  # one broken page must not stop the rest
                errors.append(f"{name}: {e}")
        try:
            for title, link in fetchers.find_news(fetch(fetchers.NEWS_URL)):
                if not self.store.q("SELECT 1 FROM finds WHERE key=?", link):
                    self.store.save_find(link, title, link, "news")
        except fetchers.FetchError as e:
            errors.append(f"GSMArena news: {e}")
        self.store.meta("discovered_at", now().isoformat(timespec="seconds"))
        self.store.meta("discover_error", "; ".join(errors[:3]) + (f" and {len(errors) - 3} more" if len(errors) > 3 else "") if errors else "-")
        return {"found": added, "examined": len(todo), "errors": errors}

    @staticmethod
    def look_again(find):
        """Price and stock change often. A curved screen or a small battery does not."""
        fixed = any(r["key"] not in ("price", "stock") for r in json.loads(find["reasons"]))
        days = CONFIG["recheck_fixed_days"] if fixed and find["kind"] == "rejected" else CONFIG["recheck_days"]
        return parse_time(find["at"]) < now() - timedelta(days=days)

    def examine(self, key, name, got):
        """File one phone from the price lists. Returns 1 when it is worth tracking."""
        brand, specs = name.split()[0], got["specs"]
        rows = rules.check(specs, got["price"], None if got["preorder"] else got["in_stock"])
        failed = [{"key": r["key"], "label": r["label"], "value": r["value"], "need": r["need"]} for r in rows if r["status"] == "fail"]
        if got["preorder"] or failed:
            self.store.save_find(key, name, got["url"], "upcoming" if got["preorder"] else "rejected", got["price"], failed)
            return 0
        pid = slug(name)
        self.store.save_phone({"id": pid, "name": name, "brand": brand, "list": "track",
                               "specs": {k: {"value": v, "source": got["url"]} for k, v in specs.items()}})
        oid = self.store.x("INSERT INTO offers(phone_id,shop,url) VALUES(?,?,?)", pid, "Smartprix", got["url"]).lastrowid
        notify(self.store.record_price(oid, got["price"], got["in_stock"]) or [])
        self.store.x("DELETE FROM finds WHERE key=?", key)
        return 1

    def run(self, force=False):
        """Everything at once: launch days, prices, then new phones. The caller holds `busy`."""
        self.launches()
        self.progress = "Checking prices"
        result = self.check_prices(force)
        last = self.store.meta("discovered_at")
        if force or not last or parse_time(last) < now() - timedelta(hours=CONFIG["discovery_hours"]):
            result.update(self.discover())
        self.progress = ""
        return result

    def launches(self):
        """One alert on launch day, so expected details get replaced with real ones."""
        for p in self.store.views():
            key = f"launch:{p['id']}"
            if p["launched"] and not self.store.meta(key):
                self.store.meta(key, "done")
                notify([self.store.alert(p["id"], "launch", f"{p['name']} launch day. Replace the expected details with the real ones.")])

    def loop(self):
        while True:
            try:
                with self.busy:
                    self.run()
            except Exception as e:
                print("Background check failed:", e, file=sys.stderr)
            time.sleep(600)


def same_text(value):
    """So 'Snapdragon 8s Gen4' and 'Snapdragon 8s Gen 4' count as the same."""
    return re.sub(r"[\s-]", "", str(value)).lower()


def clean_text(value, name, limit=120, required=False):
    if value is None and not required:
        return None
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
        raise BadRequest(f"{name} is missing or too long")
    return value.strip() or None


def clean_price(value, name="Price"):
    if isinstance(value, bool) or not isinstance(value, int) or not 1000 <= value <= 500000:
        raise BadRequest(f"{name} must be a whole number of rupees between 1,000 and 5,00,000")
    return value


class Api:
    def __init__(self, store, checker):
        self.store, self.checker = store, checker

    def state(self):
        s = self.store
        return {
            "phones": s.views(), "budget": rules.BUDGET, "now": now().isoformat(timespec="seconds"),
            "alerts": s.q("SELECT * FROM alerts ORDER BY id DESC LIMIT 100"),
            "finds": s.q("SELECT * FROM finds WHERE dismissed=0 ORDER BY price IS NULL, price, name LIMIT 400"),
            "sales": CONFIG["sales"], "sale": active_sale(), "config": {k: v for k, v in CONFIG.items() if k != "sales"},
            "discovered_at": s.meta("discovered_at"), "discover_error": s.meta("discover_error"),
            "checking": self.checker.busy.locked(), "progress": self.checker.progress, "shops": sorted(fetchers.SHOPS.values()),
        }

    def phone(self, data):
        p = self.store.raw(str(data.get("id")))
        if not p:
            raise BadRequest("That phone is not in the list")
        return p

    def check(self, data):
        if not self.checker.busy.acquire(blocking=False):
            raise BadRequest("A check is already running")
        if not data.get("id"):
            # A full check takes minutes, so it runs on its own and the page follows its progress.
            threading.Thread(target=self.full_check, daemon=True).start()
            return {"started": True}
        try:
            return self.checker.check_prices(force=True, phone_id=self.phone(data)["id"])
        finally:
            self.checker.busy.release()

    def full_check(self):
        try:
            self.checker.run(force=True)
        except Exception as e:
            print("Check failed:", repr(e), file=sys.stderr)
        finally:
            self.checker.progress = ""
            self.checker.busy.release()

    def add(self, data):
        name = clean_text(data.get("name"), "Name", 80, True)
        pid = slug(name)
        if not pid:
            raise BadRequest("The name needs letters or numbers")
        if self.store.raw(pid):
            raise BadRequest("That phone is already in the list")
        lst = data.get("list", "track")
        if lst not in LISTS:
            raise BadRequest("Unknown list")
        brand = name.split()[0]
        reason = rules.EXCLUDED_BRANDS.get(brand.lower())
        if reason:
            raise BadRequest(f"{brand} is on your excluded brands list ({reason.lower()})")
        self.store.save_phone({"id": pid, "name": name, "brand": brand, "list": lst,
                               "launch": {"date": None, "confirmed": False, "price_low": None, "price_high": None, "source": None} if lst == "upcoming" else None})
        return {"id": pid}

    def import_page(self, data):
        """Add a phone from a shop link, or from page text pasted when the site refuses us."""
        pasted = clean_text(data.get("text"), "Page text", MAX_IMPORT)
        given = clean_text(data.get("name"), "Name", 80)
        shared = clean_text(data.get("url"), "Link", 3000)
        url = importer.find_link(shared)
        if shared and not url:
            raise BadRequest("No Amazon.in, Flipkart or 91mobiles link found in that")
        if pasted:
            got = importer.read_text(pasted, url)
        elif url:
            try:
                got = importer.read_link(url)
            except fetchers.FetchError as e:
                return {"blocked": str(e)}
        else:
            raise BadRequest("Paste a link first")
        name = given or got["name"]
        if not name:
            if not pasted:
                return {"blocked": "The phone's name could not be read"}
            raise BadRequest("The phone's name could not be read. Type it in and try again")
        name = fetchers.tidy_name(name)
        brand = name.split()[0]
        reason = rules.EXCLUDED_BRANDS.get(brand.lower())
        if reason:
            raise BadRequest(f"{name} was not added: {brand} is on your excluded brands list ({reason.lower()})")
        if pasted and not got["specs"]:
            raise BadRequest("No specs found in that text. Copy the whole page, including its specifications")

        source = got["url"] or "Pasted page text"
        pid, is_new = self.place(name, brand, got["specs"])
        before = self.store.view(pid)
        old = {k: v["value"] for k, v in before["specs"].items()}
        self.store.fill_specs(pid, got["specs"], source)
        extra = self.fill_from_search(pid, name)
        if got["url"] and not self.store.q("SELECT 1 FROM offers WHERE phone_id=? AND url=?", pid, got["url"]):
            self.store.x("INSERT INTO offers(phone_id,shop,url) VALUES(?,?,?)", pid, got["shop"], got["url"])
        after = self.store.view(pid)
        # A price counts only for the exact variant the rules are checked against.
        same = all((after["specs"].get(k) or {}).get("value") == got["specs"].get(k) is not None for k in ("ram_gb", "storage_gb"))
        alerts = []
        if got["price"] or got["in_stock"] is not None:
            offer = self.store.q("SELECT id FROM offers WHERE phone_id=? AND url=?", pid, got["url"])[0]["id"]
            if same:
                alerts = self.store.record_price(offer, got["price"], got["in_stock"])
            else:
                self.store.x("UPDATE offers SET error=? WHERE id=?", "The page does not say which RAM and storage the price is for", offer)
        notify(alerts or self.store.compare(before))
        now_specs = self.store.raw(pid)["specs"]
        return {"id": pid, "name": self.store.raw(pid)["name"], "is_new": is_new, "read": len(got["specs"]), "extra": extra,
                "added": len(set(now_specs) - set(old)),
                "differs": sorted(k for k, v in got["specs"].items() if k in old and same_text(old[k]) != same_text(v)
                                  and (k, v) != ("battery_type", "Lithium-ion"))}  # shops use that for silicon-carbon too

    def place(self, name, brand, specs):
        """(id, is new): the tracked phone this page belongs to, or a new one. Other variants get their own entry."""
        key = fetchers.family(name)
        variant = [specs.get("ram_gb"), specs.get("storage_gb")]
        same = [p for p in self.store.q("SELECT id,name FROM phones") if fetchers.family(p["name"]) == key]
        for p in same:
            own = [(self.store.raw(p["id"])["specs"].get(k) or {}).get("value") for k in ("ram_gb", "storage_gb")]
            if all(a is None or b is None or a == b for a, b in zip(own, variant)):
                return p["id"], False
        if same:
            name = f"{name} ({' / '.join(f'{n} GB' if n else 'not confirmed' for n in variant)})"
        pid = slug(name)
        if not pid:
            raise BadRequest("The name needs letters or numbers")
        self.store.save_phone({"id": pid, "name": name, "brand": brand, "list": "track"})
        return pid, True

    def fill_from_search(self, pid, name):
        """Shop pages leave out most specs. If the search already knows this phone, use its Smartprix page for the gaps."""
        key = fetchers.family(name)
        known = self.store.q("SELECT url FROM finds WHERE key=? AND kind IN ('rejected','upcoming')", key)
        self.store.x("DELETE FROM finds WHERE key=?", key)
        if not known or fetchers.shop_for(known[0]["url"]) != "Smartprix":
            return 0
        try:
            found = fetchers.read_candidate(known[0]["url"])
        except fetchers.FetchError:
            return 0
        have = self.store.raw(pid)["specs"]
        specs = found["specs"]
        if any((have.get(k) or {}).get("value") != specs.get(k) for k in ("ram_gb", "storage_gb")):
            # Another variant: its RAM, storage and memory types may not apply to this one.
            specs = {k: v for k, v in specs.items() if k not in ("ram_gb", "storage_gb", "ram_type", "storage_type")}
        self.store.fill_specs(pid, specs, found["url"])
        return len(self.store.raw(pid)["specs"]) - len(have)

    def edit(self, data):
        """Fill in specs by hand. null puts a spec back to 'not confirmed'."""
        p = self.phone(data)
        before = self.store.view(p["id"])
        for key, value in (data.get("specs") or {}).items():
            kind = SPEC_TYPES.get(key)
            if not kind:
                raise BadRequest(f"Unknown spec {key}")
            if value is None:
                p["specs"].pop(key, None)
                continue
            if type(value) is not kind or (kind is str and not 0 < len(value) <= 80) or (kind is int and not 0 <= value < 10**8):
                raise BadRequest(f"Wrong value for {key}")
            p["specs"][key] = {"value": value, "source": "Entered by you"}
        if "list" in data:
            if data["list"] not in LISTS:
                raise BadRequest("Unknown list")
            p["list"] = data["list"]
        if "note" in data:
            p["note"] = clean_text(data["note"], "Note", 300)
        if "launch" in data and data["launch"] is not None:
            new = data["launch"]
            date = new.get("date") or None
            if date and not re.fullmatch(r"\d{4}-\d\d-\d\d", str(date)):
                raise BadRequest("Launch date must look like 2027-01-07")
            p["launch"] = {"date": date, "confirmed": bool(new.get("confirmed")), "source": (p["launch"] or {}).get("source"),
                           **{k: clean_price(new[k], "Expected price") if new.get(k) else None for k in ("price_low", "price_high")}}
        self.store.save_phone(p)
        notify(self.store.compare(before))
        return {"id": p["id"]}

    def offer(self, data):
        """Add a shop link, or record a price seen by hand on an existing one."""
        p = self.phone(data)
        if data.get("offer_id") is not None:
            row = self.store.q("SELECT id FROM offers WHERE id=? AND phone_id=?", data["offer_id"], p["id"])
            if not row:
                raise BadRequest("That shop link is gone")
            if data.get("remove"):
                self.store.x("DELETE FROM offers WHERE id=?", data["offer_id"])
                return {"id": p["id"]}
            oid = row[0]["id"]
        else:
            url = clean_text(data.get("url"), "Link", 600, True)
            shop = fetchers.shop_for(url)
            if not shop:
                raise BadRequest("Use an https link from Amazon.in, Flipkart, 91mobiles or Smartprix")
            if self.store.q("SELECT 1 FROM offers WHERE phone_id=? AND url=?", p["id"], url):
                raise BadRequest("That link is already added")
            oid = self.store.x("INSERT INTO offers(phone_id,shop,url) VALUES(?,?,?)", p["id"], shop, url).lastrowid
        if data.get("price") is not None:
            if data.get("in_stock") not in (True, False, None):
                raise BadRequest("Stock must be yes, no or not confirmed")
            notify(self.store.record_price(oid, clean_price(data["price"]), data.get("in_stock"), "Entered by you"))
        return {"id": p["id"], "offer_id": oid}

    def remove(self, data):
        p = self.phone(data)
        self.store.x("DELETE FROM phones WHERE id=?", p["id"])
        # Remember the choice, or the next search would bring it straight back.
        key = fetchers.family(p["name"])
        self.store.save_find(key, p["name"], "", "deleted")
        self.store.x("UPDATE finds SET dismissed=1 WHERE key=?", key)
        return {}

    def seen(self, _):
        self.store.x("UPDATE alerts SET seen=1")
        return {}

    def dismiss(self, data):
        self.store.x("UPDATE finds SET dismissed=1 WHERE key=?", str(data.get("key")))
        return {}


POSTS = ("check", "import", "add", "edit", "offer", "remove", "seen", "dismiss")


def make_server(api, port, host="127.0.0.1"):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, body, ctype="application/json"):
            body = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", f"{ctype}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            """Only this device's own page may talk to the API (blocks DNS rebinding)."""
            if re.fullmatch(r"(localhost|127\.0\.0\.1)(:\d+)?", self.headers.get("Host", "")):
                return True
            self.reply(403, {"error": "Open this site as http://localhost"})
            return False

        def do_GET(self):
            if not self.local():
                return
            path = urlsplit(self.path).path
            if path == "/api/state":
                self.reply(200, api.state())
            elif path in STATIC:
                name, ctype = STATIC[path]
                self.reply(200, (ROOT / "static" / name).read_bytes(), ctype)
            else:
                self.reply(404, {"error": "Not found"})

        def do_POST(self):
            if not self.local():
                return
            action = urlsplit(self.path).path.removeprefix("/api/")
            # Other websites cannot send JSON here without a permission this server never gives.
            if self.headers.get_content_type() != "application/json":
                return self.reply(415, {"error": "Send JSON"})
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if action not in POSTS:
                    return self.reply(404, {"error": "Not found"})
                if not 0 <= size <= (MAX_IMPORT * 4 if action == "import" else 50000):
                    raise BadRequest("Request too large")
                data = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(data, dict):
                    raise BadRequest("Send a JSON object")
                self.reply(200, (api.import_page if action == "import" else getattr(api, action))(data))
            except (BadRequest, ValueError) as e:
                self.reply(400, {"error": str(e)})
            except Exception as e:
                print("Request failed:", repr(e), file=sys.stderr)
                self.reply(500, {"error": "Something went wrong. See the Termux window."})

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)


def main():
    ap = argparse.ArgumentParser(description="Phone Checker")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--no-background", action="store_true", help="only check prices when asked")
    args = ap.parse_args()
    store = Store(stale_hours=CONFIG["stock_stale_hours"])
    checker = Checker(store)
    server = make_server(Api(store, checker), args.port)
    if not args.no_background:
        threading.Thread(target=checker.loop, daemon=True).start()
    print(f"Phone Checker is running at http://localhost:{args.port}  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
