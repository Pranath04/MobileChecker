"""SQLite storage: phones, shop links, price history, alerts and new finds."""
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import rules

ROOT = Path(__file__).parent
IST = timezone(timedelta(hours=5, minutes=30))
SCHEMA = """
CREATE TABLE IF NOT EXISTS phones(id TEXT PRIMARY KEY, name TEXT NOT NULL, brand TEXT NOT NULL,
  list TEXT NOT NULL, specs TEXT NOT NULL, launch TEXT, last_price TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS offers(id INTEGER PRIMARY KEY, phone_id TEXT NOT NULL REFERENCES phones(id) ON DELETE CASCADE,
  shop TEXT NOT NULL, url TEXT NOT NULL, price INTEGER, in_stock INTEGER, checked_at TEXT, tried_at TEXT, error TEXT,
  UNIQUE(phone_id, url));
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, phone_id TEXT NOT NULL REFERENCES phones(id) ON DELETE CASCADE,
  at TEXT NOT NULL, price INTEGER NOT NULL, source TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, phone_id TEXT REFERENCES phones(id) ON DELETE CASCADE,
  at TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS finds(key TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL, kind TEXT NOT NULL,
  at TEXT NOT NULL, price INTEGER, reasons TEXT NOT NULL DEFAULT '[]', dismissed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""


def now():
    return datetime.now(IST)


def money(n):
    """Indian grouping: 145999 -> ₹1,45,999."""
    s = str(int(n))
    head, tail = s[:-3], s[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join(groups + [tail])


def parse_time(text):
    d = datetime.fromisoformat(text)
    return d if d.tzinfo else d.replace(tzinfo=IST)


class Store:
    def __init__(self, path=ROOT / "data" / "phones.db", seed=ROOT / "data" / "seed_phones.json", stale_hours=72):
        self.lock = threading.RLock()
        self.stale_hours = stale_hours
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        if seed and not self.q("SELECT 1 FROM phones LIMIT 1"):
            for p in json.loads(Path(seed).read_text(encoding="utf-8")):
                self.save_phone(p)
                for o in p["offers"]:
                    self.x("INSERT INTO offers(phone_id,shop,url,price,in_stock,checked_at) VALUES(?,?,?,?,?,?)",
                           p["id"], o["shop"], o["url"], o["price"], o["in_stock"], o["checked_at"])
                for h in p["history"]:
                    self.x("INSERT INTO history(phone_id,at,price,source) VALUES(?,?,?,?)",
                           p["id"], h["at"], h["price"], h["source"])

    def close(self):
        self.db.close()

    def q(self, sql, *args):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def x(self, sql, *args):
        with self.lock, self.db:
            return self.db.execute(sql, args)

    def save_phone(self, p):
        def dump(v):
            return json.dumps(v, ensure_ascii=False) if v is not None else None
        self.x("""INSERT INTO phones(id,name,brand,list,specs,launch,last_price,note) VALUES(?,?,?,?,?,?,?,?)
                  ON CONFLICT(id) DO UPDATE SET name=excluded.name, brand=excluded.brand, list=excluded.list,
                  specs=excluded.specs, launch=excluded.launch, last_price=excluded.last_price, note=excluded.note""",
               p["id"], p["name"], p["brand"], p["list"], dump(p.get("specs") or {}), dump(p.get("launch")),
               dump(p.get("last_price")), p.get("note"))

    def meta(self, key, value=None):
        if value is not None:
            self.x("INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, value)
            return value
        row = self.q("SELECT value FROM meta WHERE key=?", key)
        return row[0]["value"] if row else None

    def raw(self, phone_id):
        rows = self.q("SELECT * FROM phones WHERE id=?", phone_id)
        if not rows:
            return None
        p = rows[0]
        for k in ("specs", "launch", "last_price"):
            p[k] = json.loads(p[k]) if p[k] else ({} if k == "specs" else None)
        return p

    def current(self, p):
        """(price, stock, offer): cheapest confirmed in-stock offer, else the cheapest known price."""
        offers = self.q("SELECT * FROM offers WHERE phone_id=?", p["id"])
        limit = now() - timedelta(hours=self.stale_hours)
        for o in offers:
            o["in_stock"] = None if o["in_stock"] is None else bool(o["in_stock"])
            o["stale"] = not o["checked_at"] or parse_time(o["checked_at"]) < limit
        priced = [o for o in offers if o["price"]]
        live = [o for o in priced if o["in_stock"] and not o["stale"]]
        if live:
            best = min(live, key=lambda o: o["price"])
            return best["price"], True, best, offers
        maybe = [o for o in priced if o["in_stock"] is not False]
        if maybe:
            best = min(maybe, key=lambda o: o["price"])
            return best["price"], None, best, offers
        # Sold out in every shop we could read recently. Links never read say nothing either way.
        read = [o for o in offers if o["in_stock"] is not None and not o["stale"]]
        stock = False if read and all(o["in_stock"] is False for o in read) else None
        if priced:
            best = min(priced, key=lambda o: o["price"])
            return best["price"], stock, best, offers
        return (p["last_price"] or {}).get("price"), stock, None, offers

    def view(self, phone_id):
        p = self.raw(phone_id)
        if not p:
            return None
        price, stock, best, offers = self.current(p)
        specs = {k: v["value"] for k, v in p["specs"].items()}
        rows = rules.check(specs, price, stock)
        launch = p["launch"]
        launched = None
        if launch:
            launched = bool(launch.get("date") and launch["date"] <= now().date().isoformat())
        points, parts = rules.score(p["brand"], specs)
        p.update(price=price, in_stock=stock, best=best, offers=offers, rules=rows,
                 verdict=rules.verdict(p["brand"], rows), score=points, score_parts=parts, launched=launched,
                 brand_note=rules.BRAND_NOTES.get(p["brand"].lower()),
                 excluded=rules.EXCLUDED_BRANDS.get(p["brand"].lower()),
                 over=price - rules.BUDGET if price and price > rules.BUDGET else 0,
                 history=self.q("SELECT at,price,source FROM history WHERE phone_id=? ORDER BY at,id", phone_id))
        return p

    def views(self):
        # AnTuTu breaks ties because it is the most important spec.
        out = [self.view(r["id"]) for r in self.q("SELECT id FROM phones")]
        return sorted(out, key=lambda p: (-p["score"], -((p["specs"].get("antutu") or {}).get("value") or 0), p["name"]))

    def save_find(self, key, name, url, kind, price=None, reasons=()):
        self.x("""INSERT INTO finds(key,name,url,kind,at,price,reasons) VALUES(?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET
                  name=excluded.name, url=excluded.url, kind=excluded.kind, at=excluded.at, price=excluded.price, reasons=excluded.reasons""",
               key, name, url, kind, now().isoformat(timespec="seconds"), price, json.dumps(list(reasons), ensure_ascii=False))

    def fill_specs(self, phone_id, specs, source):
        """Add specs we did not have, and refresh ones that came from this same page.
        Specs from anywhere else, including your own edits, are left alone."""
        p = self.raw(phone_id)
        new = {k: {"value": v, "source": source} for k, v in specs.items() if p["specs"].get(k, {"source": source})["source"] == source}
        if new:
            p["specs"].update(new)
            self.save_phone(p)

    def alert(self, phone_id, kind, text):
        self.x("INSERT INTO alerts(phone_id,at,kind,text) VALUES(?,?,?,?)", phone_id, now().isoformat(timespec="seconds"), kind, text)
        return text

    def record_price(self, offer_id, price, in_stock, source=None):
        """Save a successful check. Returns the alert texts it caused."""
        offer = self.q("SELECT * FROM offers WHERE id=?", offer_id)[0]
        pid = offer["phone_id"]
        before = self.view(pid)
        at = now().isoformat(timespec="seconds")
        self.x("UPDATE offers SET price=COALESCE(?,price), in_stock=?, checked_at=?, tried_at=?, error=NULL WHERE id=?",
               price, in_stock, at, at, offer_id)
        source = source or offer["shop"]
        if price and in_stock is not False:  # nobody can buy at a sold-out price
            last = self.q("SELECT price,at FROM history WHERE phone_id=? AND source=? ORDER BY at DESC,id DESC LIMIT 1", pid, source)
            if not last or last[0]["price"] != price or last[0]["at"][:10] != at[:10]:
                self.x("INSERT INTO history(phone_id,at,price,source) VALUES(?,?,?,?)", pid, at, price, source)
        return self.compare(before)

    def compare(self, before):
        """Raise alerts for whatever changed since `before`."""
        after = self.view(before["id"])
        name, old, new = before["name"], before["price"], after["price"]
        if after["verdict"] == "match" and before["verdict"] != "match":
            return [self.alert(before["id"], "match", f"{name} now passes every must-have rule at {money(new)}.")]
        # A sold-out price is not a drop anyone can use.
        if old and new and new < old and after["in_stock"] is not False:
            text = f"{name} dropped {money(old - new)} to {money(new)}."
            if new <= rules.BUDGET < old:
                text += " It is now inside your budget."
            return [self.alert(before["id"], "drop", text)]
        return []
