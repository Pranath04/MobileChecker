"""Turns an Amazon, Flipkart or 91mobiles phone page into our specs.

Input is either a link we can read ourselves, or the page's text pasted by a
person when the site refuses automatic visits. Every value must match a strict
pattern for its label; anything else is left out and shows as "not confirmed".
"""
import html
import json
import re
from urllib.parse import parse_qs, urlsplit

import fetchers
import rules

BRANDS = "|".join([*rules.BRAND_ORDER, *rules.EXCLUDED_BRANDS])


def find_link(text):
    """The first supported link in a pasted link or 'share' message."""
    for url in re.findall(r"https?://[^\s<>\"']+", text or ""):
        url = re.sub(r"^http:", "https:", url.rstrip(".,)"))
        if fetchers.shop_for(url) or fetchers.is_short_link(url):
            return url
    return None


def clean_link(url):
    """Drop tracking from a product link, keeping what identifies the phone and variant."""
    parts = urlsplit(url)
    shop = fetchers.shop_for(url)
    if shop == "Amazon":
        m = re.search(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})", parts.path)
        return f"https://www.amazon.in/dp/{m.group(1)}" if m else None
    if shop == "Flipkart":
        if "/p/" not in parts.path:
            return None
        pid = parse_qs(parts.query).get("pid")
        return f"https://www.flipkart.com{parts.path}" + (f"?pid={pid[0]}" if pid else "")
    return f"https://{parts.hostname}{parts.path}" if parts.path.strip("/") else None


def product_name(title):
    """'OnePlus Nord 6 | 8GB+256GB | ...' -> 'OnePlus Nord 6'. None when it does not start with a phone brand."""
    name = re.split(r"\s*[|(,:\[]|\s+[-–]\s+|\s+(?:with|price in|smartphone|full spec|specifications)\b", title.strip(), maxsplit=1, flags=re.I)[0]
    name = re.sub(r"\s+\d+\s*GB.*", "", name, flags=re.I).strip()
    if not re.match(rf"(?:{BRANDS})\s+\S", name, re.I) or not re.search(r"\d", name) or len(name) > 50:
        return None
    return fetchers.tidy_name(name)


# --- reading one value -----------------------------------------------------

def _size(text):
    # "8 GB / 12 GB" describes several variants, so it does not settle which one this is.
    sizes = re.findall(r"(\d+)\s*(GB|TB)\b", text, re.I)
    if len(sizes) != 1 or not re.match(r"\s*\d", text):
        return None
    return int(sizes[0][0]) * (1024 if sizes[0][1].upper() == "TB" else 1)


def _flag(text):
    m = re.match(r"\s*(yes|no)\b", text, re.I)
    return None if not m else m.group(1).lower() == "yes"


def _match(pattern, convert=str):
    def read(text):
        m = re.search(pattern, text, re.I)
        return convert(m.group(1)) if m else None
    return read


def _int(text):
    return int(text.replace(",", ""))


def _panel(text):
    return "AMOLED" if re.search("amoled", text, re.I) else "LCD" if re.search(r"\blcd\b", text, re.I) else None


def _shape(text):
    return "Curved" if re.search(r"\bcurved\b", text, re.I) else "Flat" if re.search(r"\bflat\b", text, re.I) else None


def _processor(text):
    m = re.search(r"\b((?:Snapdragon|Dimensity|Exynos|Tensor)\s+(?:\d+\w*|G\d)(?:[\s-]?(?:Gen\s?\d|Elite|Turbo|Max|Ultra|Super|Plus|Pro)\b)*)", text, re.I)
    return m.group(1) if m else None


def _main_camera(text):
    """Only the first camera: a Sony zoom or selfie camera must not count as the main one."""
    parts = re.split(r"(?=\b\d+\s*MP\b)", text)
    first = next((p for p in parts if re.match(r"\d+\s*MP", p, re.I)), text if len(parts) == 1 else "")
    return re.split(r"\bsecondary\b|\s\+\s", first, flags=re.I)[0]


def _sensor(text):
    m = re.search(r"\b((?:Sony|Samsung|Omni\s?Vision)\s+(?:IMX|LYT|ISOCELL|OV|S5K|HP|JN|GN)[\w-]*(?:\s(?:HP|JN|GN)\w+)?|IMX\s?\d+|LYT(?:IA)?-?\s?\d+\w?|ISOCELL\s\w+|OV\d+\w*)",
                  _main_camera(text), re.I)
    return m.group(1) if m else None


def _ois(text):
    return True if re.search(r"\bOIS\b", _main_camera(text)) else None


def _android(text):
    # Pages keep showing the launch version, so an older one may be out of date rather than a real fail.
    m = re.search(r"Android\s*(?:v|version)?\s*(\d+)", text, re.I)
    return int(m.group(1)) if m and int(m.group(1)) >= 16 else None


def _ip(text):
    found = re.findall(r"IP[0-9X]{2}K?", text.upper())
    return " / ".join(dict.fromkeys(found)) or None


def _glass(text):
    return text.strip()[:60] if re.search(r"glass|gorilla|victus|shield|schott|dragontrail", text, re.I) else None


# spec -> (labels that may hold it, reader). Labels are compared in lower case.
READERS = [
    ("antutu", ("antutu score", "antutu", "antutu benchmark score", "antutu benchmark"), _match(r"^\s*(\d[\d,]{5,})", _int)),
    ("processor", ("chipset", "processor", "processor type", "processor name", "cpu model"), _processor),
    ("ram_gb", ("ram", "ram capacity", "ram memory installed size", "ram memory installed"), _size),
    ("ram_type", ("ram type", "ram memory technology"), _match(r"\b(LPDDR\dX?)", str.upper)),
    ("storage_gb", ("internal storage", "internal memory", "storage", "storage capacity", "memory storage capacity"), _size),
    ("storage_type", ("storage type",), _match(r"\bUFS\s*(\d(?:\.\d)?)", lambda v: f"UFS {float(v)}")),
    ("battery_mah", ("battery capacity", "capacity", "battery", "battery power rating", "battery power"),
     _match(r"(\d[\d,]{3,})\s*(?:mAh|milliamp)", _int)),
    ("battery_type", ("battery type", "type", "battery", "battery cell composition"), fetchers.battery_type),
    ("charging_w", ("quick charging", "fast charging", "charging", "charging speed"), _match(r"(\d{2,3})\s*W\b", _int)),
    ("display_type", ("display type", "screen type", "resolution type", "display", "display technology"), _panel),
    ("display_shape", ("display type", "screen type", "display", "display design", "display shape"), _shape),
    ("main_sensor", ("image sensor", "camera sensor", "primary camera", "main camera", "rear camera", "primary", "camera setup"), _sensor),
    ("ois", ("ois", "optical image stabilisation", "optical image stabilization", "optical image stabilisation (ois)"), _flag),
    ("ois", ("primary camera", "main camera", "rear camera", "primary"), _ois),
    ("android", ("operating system", "os", "os version", "android version"), _android),
    ("os_updates", ("os updates", "software updates", "android updates", "os upgrades"), _match(r"\b(\d)\s*years?", int)),
    ("ip", ("ip rating", "water resistance", "waterproof", "dust resistance", "water & dust resistance", "water resistance level"), _ip),
    ("wifi", ("wi-fi version", "wifi version", "wi-fi", "wifi", "wlan"), fetchers.wifi_version),
    ("bluetooth", ("bluetooth version", "bluetooth"), _match(r"(?:^|\bv|\s)(\d\.\d)\b")),
    ("glass", ("screen protection", "display protection", "glass type", "protection", "cover glass"), _glass),
    ("nfc", ("nfc",), _flag),
]
LABELS = {label for _, labels, _ in READERS for label in labels} | {"curved display"}


def specs_from_pairs(pairs):
    values = {}
    for label, value in pairs:
        values.setdefault(re.sub(r"\s+", " ", label).strip(" :*").lower(), []).append(value)
    out = {}
    for spec, labels, read in READERS:
        for label in labels:
            for text in values.get(label, []):
                got = read(text)
                if got is not None and spec not in out:
                    out[spec] = got
    curved = next((f for f in map(_flag, values.get("curved display", [])) if f is not None), None)
    if curved is not None:
        out["display_shape"] = "Curved" if curved else "Flat"
    return out


def specs_from_title(title):
    """Sellers put a few specs in the product title; Amazon's phone page shows little else."""
    ram, storage = fetchers.variant_in(title)
    battery = re.search(r"(\d[\d,]{3,})\s*mAh", title, re.I)
    out = {"ram_gb": ram, "storage_gb": storage, "processor": _processor(title), "battery_mah": _int(battery.group(1)) if battery else None}
    return {k: v for k, v in out.items() if v}


# --- finding label/value pairs ----------------------------------------------

def flipkart_pairs(page):
    text = r'"text":\[((?:"(?:[^"\\]|\\.)*",?)+)\]\}\},"label_0":\{"value":\{"text":("(?:[^"\\]|\\.)*")\}\}'
    return [(json.loads(label), "; ".join(json.loads(f"[{value}]"))) for value, label in re.findall(text, page)]


def table_pairs(page):
    """Two-cell table rows, which is how Amazon and 91mobiles lay out specs."""
    out = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", page, re.S | re.I):
        cells = [fetchers.strip_tags(c) for c in re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", row, re.S | re.I)]
        if len(cells) == 2 and all(cells):
            out.append(tuple(cells))
    return out


def text_pairs(text):
    """Pairs from copied page text: 'RAM<tab>8 GB', 'RAM: 8 GB', 'RAM 8 GB', or the value on the next line."""
    lines = [re.sub(r"[\u200b-\u200f\u00a0]", " ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    out = []
    by_length = sorted(LABELS, key=len, reverse=True)
    for i, line in enumerate(lines):
        cells = [c.strip() for c in re.split(r"\t+|\s\|\s|\s{3,}", line) if c.strip()]
        if len(cells) > 2:
            continue  # a comparison table: the other columns are other phones
        if len(cells) == 2:
            out.append((cells[0], cells[1]))
            continue
        bare = line.strip(" :").lower()
        if bare in LABELS:
            if i + 1 < len(lines) and lines[i + 1].strip(" :").lower() not in LABELS:
                out.append((bare, lines[i + 1]))
            continue
        label = next((k for k in by_length if re.match(re.escape(k) + r"(?:\s*:|\s)", bare)), None)
        if label and len(line) < 200:
            out.append((label, line[len(label):].strip(" :")))
    return out


# --- whole pages -------------------------------------------------------------

def read_link(url):
    """Read a product page. Raises FetchError when the site refuses or the page is not a phone."""
    final, page = fetchers.fetch(url)
    link = clean_link(final)
    if not link:
        raise fetchers.FetchError("That link does not open a single phone's page")
    shop = fetchers.shop_for(link)
    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
    title = fetchers.strip_tags(title.group(1)) if title else ""
    got = {"title": title, "price": None, "in_stock": None}
    try:
        got.update(fetchers.read_amazon(page) if shop == "Amazon" else fetchers.read_schema(page))
    except fetchers.FetchError:
        if shop != "91mobiles":  # its spec table is useful even without a price
            raise
    if got.get("preorder"):
        got.update(price=None, in_stock=None)
    name = product_name(got["title"]) or product_name(title)
    pairs = flipkart_pairs(page) if shop == "Flipkart" else table_pairs(page)
    # On 91mobiles the headline price can belong to any variant, so only the specs are taken.
    if shop == "91mobiles":
        got.update(price=None, in_stock=None)
    specs = {**specs_from_title(title), **specs_from_title(got["title"]), **specs_from_pairs(pairs)}
    return {"name": name, "url": link, "shop": shop, "specs": specs, "price": got["price"], "in_stock": got["in_stock"]}


def name_from_link(url):
    """'.../vivo-t5-pro-price-in-india' -> 'vivo T5 Pro'."""
    m = re.search(rf"/((?:{BRANDS})-[a-z0-9-]+?)(?:-price-in-india|-5g-price|$)", urlsplit(url or "").path, re.I)
    if not m:
        return None
    words = [w.upper() if re.fullmatch(r"[a-z]{0,2}\d+[a-z]{0,2}", w) else w.capitalize() for w in m.group(1).split("-")]
    return product_name(" ".join(words))


def read_text(text, url=None):
    """Read a page's copied text. Price and stock are left out: the text mixes in prices of other phones."""
    link = clean_link(url) if url and fetchers.shop_for(url) else None
    titles = [(n, line) for line in text.splitlines() if (n := product_name(line))]
    linked = name_from_link(link)
    pick = next((t for t in titles if linked and fetchers.family(t[0]) == fetchers.family(linked)), None)
    if not pick and not linked and titles:
        pick = titles[0]
    specs = {**(specs_from_title(pick[1]) if pick else {}), **specs_from_pairs(text_pairs(text))}
    return {"name": pick[0] if pick else linked, "url": link, "shop": fetchers.shop_for(link) if link else None,
            "specs": specs, "price": None, "in_stock": None}
