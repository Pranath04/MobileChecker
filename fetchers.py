"""Reads shop and news pages. Uses only the standard library so it runs in Termux as is.

Anything a page does not clearly say comes back as None. A blocked or changed
page raises FetchError, so an old price is never passed off as a fresh one.
"""
import gzip
import html
import json
import re
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit

import rules

SHOPS = {"amazon.in": "Amazon", "flipkart.com": "Flipkart", "smartprix.com": "Smartprix", "91mobiles.com": "91mobiles"}
SHORT_LINKS = ("amzn.in", "amzn.to")  # what the Amazon app shares
NEWS_HOST = "gsmarena.com"
UA = "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0 Mobile Safari/537.36"
DESKTOP_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0 Safari/537.36"
MAX_BYTES = 6_000_000


class FetchError(Exception):
    pass


def shop_for(url):
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https":
        return None
    return next((name for dom, name in SHOPS.items() if host == dom or host.endswith("." + dom)), None)


def is_short_link(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and (parts.hostname or "").lower() in SHORT_LINKS


def _known(url):
    host = (urlsplit(url).hostname or "").lower()
    return bool(shop_for(url)) or is_short_link(url) or (url.startswith("https://") and (host == NEWS_HOST or host.endswith("." + NEWS_HOST)))


class _StayOnKnownSites(urllib.request.HTTPRedirectHandler):
    """A pasted link may redirect, but only to a site we already use."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        newurl = re.sub(r"^http:", "https:", newurl)
        if not _known(newurl):
            raise FetchError("The link leads to a site that is not supported")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_StayOnKnownSites)


def get(url):
    return fetch(url)[1]


def fetch(url, timeout=25):
    """(final address, page text)"""
    if not _known(url):
        raise FetchError("That site is not supported")
    # GSMArena sends phone browsers to another address, so ask it for the desktop page.
    agent = DESKTOP_UA if "gsmarena.com" in url else UA
    req = urllib.request.Request(url, headers={
        "User-Agent": agent, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-IN,en;q=0.9", "Accept-Encoding": "gzip"})
    try:
        with _opener.open(req, timeout=timeout) as res:
            final = res.geturl()
            body = res.read(MAX_BYTES)
            if res.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
    except urllib.error.HTTPError as e:
        raise FetchError(f"The site refused the request (HTTP {e.code})") from e
    except (OSError, EOFError) as e:
        raise FetchError(f"Could not reach the site ({getattr(e, 'reason', e)})") from e
    text = body.decode("utf-8", "replace")
    if re.search(r"api-services-support@amazon|/errors/validateCaptcha|<title>\s*(Robot Check|Just a moment)", text, re.I):
        raise FetchError("The site asked for a robot check")
    return final, text


def rupees(text):
    m = re.search(r"(\d[\d,]*)(?:\.\d+)?", str(text or ""))
    return int(m.group(1).replace(",", "")) if m else None


def strip_tags(fragment):
    fragment = re.sub(r"<(script|style)\b.*?</\1>", " ", fragment, flags=re.S | re.I)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def json_ld(page):
    """Yield every JSON-LD object in the page, nested ones included."""
    def walk(node):
        if isinstance(node, dict):
            yield node
            node = list(node.values())
        if isinstance(node, list):
            for child in node:
                yield from walk(child)
    for block in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            yield from walk(json.loads(block))
        except ValueError:
            continue


def variant_in(text):
    """RAM and storage named in a title, as (ram, storage); None where absent."""
    t = text or ""
    ram = re.search(r"(\d+)\s*GB\s*(?:LPDDR\w*\s*)?RAM", t, re.I)
    sizes = [int(n) for n in re.findall(r"(\d+)\s*GB", t, re.I)]
    storage = next((n for n in sizes if n >= 64), None)
    if ram:
        return int(ram.group(1)), storage
    small = next((n for n in sizes if n <= 24), None)
    return small, storage


def read_amazon(page):
    title = re.search(r'id="(?:productTitle|title)"[^>]*>(.*?)</(?:span|h1)', page, re.S)
    if not title:
        raise FetchError("No product found on the page")
    avail = re.search(r'id="availability"[^>]*>(.*?)</div>', page, re.S)
    avail = strip_tags(avail.group(1)).lower() if avail else ""
    stock = None
    if "unavailable" in avail or "out of stock" in avail:
        stock = False
    elif "in stock" in avail or re.search(r"only \d+ left", avail) or 'id="add-to-cart-button"' in page:
        stock = True
    price = None
    # Only the main price box: other prices on the page belong to other products.
    for box in ("corePriceDisplay_mobile_feature_div", "corePriceDisplay_desktop_feature_div", "corePrice_feature_div"):
        at = page.find(f'id="{box}"')
        if at < 0:
            continue
        m = re.search(r'class="a-price-whole"[^>]*>\s*([\d,]+)', page[at:at + 6000]) or \
            re.search(r'class="a-offscreen"[^>]*>\s*₹\s*([\d,]+)', page[at:at + 6000])
        if m:
            price = rupees(m.group(1))
            break
    return {"title": strip_tags(title.group(1)), "price": price, "in_stock": stock}


def read_schema(page):
    """Flipkart and most other shops publish a schema.org Product."""
    for node in json_ld(page):
        kind = node.get("@type")
        if kind != "Product" and not (isinstance(kind, list) and "Product" in kind):
            continue
        offers = node.get("offers")
        offers = offers[0] if isinstance(offers, list) and offers else offers
        if not isinstance(offers, dict):
            continue
        avail = str(offers.get("availability") or "").lower()
        stock = True if "instock" in avail or "limitedavailability" in avail else \
            False if "outofstock" in avail or "soldout" in avail or "discontinued" in avail else None
        return {"title": html.unescape(str(node.get("name") or "")), "preorder": "preorder" in avail,
                "price": rupees(offers.get("price") or offers.get("lowPrice")), "in_stock": stock}
    raise FetchError("No product found on the page")


def battery_type(text):
    if re.search(r"\bsi/?c\b|silicon", text, re.I):
        return "Silicon-carbon"
    return "Lithium-ion" if re.search(r"\bli-?\s?(ion|po)|lithium", text, re.I) else None


def wifi_version(text):
    """Many pages list only older Wi-Fi bands, so only an explicit version counts."""
    versions = [int(v) for v in re.findall(r"Wi-?Fi\s*([4-8])\b(?!\s*GHz|\.)", text, re.I)]
    versions += [7] if re.search(r"(802\.11\s?|/)be\b", text) else [6] if re.search(r"(802\.11\s?|/)ax\b", text) else []
    return max(versions, default=None)


def spec_table(page):
    """The full spec table on a Smartprix page as {"Group/Title": (text, icon)}; icon is True, False or None."""
    out = {}
    for group in page.split('<div class="sm-fullspecs-grp">')[1:]:
        head = re.search(r'<div class="title">(.*?)</div>', group, re.S)
        body = group.split("</table>")[0]
        for title, cell in re.findall(r'<td class="title">(.*?)</td>\s*<td>(.*?)</td>', body, re.S):
            icon = True if "fill:green" in cell else False if "fill:red" in cell else None
            out.setdefault(f"{strip_tags(head.group(1)) if head else ''}/{strip_tags(title)}", (strip_tags(cell), icon))
    return out


def read_specs(page):
    """Turn a Smartprix spec table into our specs. Anything unclear is left out."""
    table = spec_table(page)

    def cell(title, group=None):
        for key, value in table.items():
            g, t = key.split("/", 1)
            if t == title and (group is None or g == group):
                return value
        return "", None

    def num(pattern, text):
        m = re.search(pattern, text, re.I)
        return int(m.group(1).replace(",", "")) if m else None

    def flag(value):
        text, icon = value
        return icon if icon is not None else True if text.lower().startswith("yes") else False if text.lower() == "no" else None

    specs = {
        "ram_gb": num(r"^(\d+)\s*GB", cell("RAM")[0]), "storage_gb": num(r"^(\d+)\s*GB", cell("Storage")[0]),
        "antutu": num(r"([\d,]{6,})\s*(?:\(Total\))?", cell("AnTuTu Score")[0]),
        "os_updates": num(r"(\d+)\s*year", cell("OS Updates")[0]), "nfc": flag(cell("NFC")),
        "battery_mah": num(r"([\d,]{4,})\s*mAh", cell("Size", "Battery")[0]),
        "charging_w": num(r"([\d,]+)\s*W\b", cell("Fast Charging")[0]),
        "processor": re.sub(r"^(Qualcomm|Mediatek|Samsung)\s+", "", cell("Chipset")[0], flags=re.I),
    }
    ram = re.match(r"LPDDR\d(?:X|x)?", cell("RAM Type")[0])
    specs["ram_type"] = ram.group(0).upper() if ram else None
    ufs = rules.ufs_version(cell("Storage Type")[0])
    specs["storage_type"] = f"UFS {ufs}" if ufs else None
    specs["battery_type"] = battery_type(cell("Type", "Battery")[0] + " " + cell("Size", "Battery")[0])
    panel = cell("Type", "Display")[0]
    specs["display_type"] = "AMOLED" if "AMOLED" in panel.upper() else "LCD" if "LCD" in panel.upper() else None
    curved = flag(cell("Curved Display"))
    specs["display_shape"] = None if curved is None else "Curved" if curved else "Flat"

    # Only the first camera listed is the main one; other cameras must not stand in for it.
    main = re.split(r"(?<!^)(?=\b\d+ MP ƒ)", cell("Rear Camera")[0])[0]
    named = re.search(r"Sensor: ([^,]+?)(?=,| Megapixels| Sensor Size| Dual-axis|$)", main)
    sensor = named.group(1) if named else re.split(r"[,;/+&]", cell("Camera Sensor")[0])[0]
    specs["main_sensor"] = sensor.replace("CMOS", "").strip() if re.search(r"[A-Za-z]{2}", sensor) else None
    ois = flag(cell("OIS"))
    specs["ois"] = True if ois or re.search(r"Optical Image Stabili[sz]ation: Yes|\bOIS\b", main) else ois
    front = cell("Front Camera")[0]
    named = re.search(r"Sensor: ([^,]+?)(?=,| Megapixels| Sensor Size| Dual-axis|$)", front)
    specs["front_sensor"] = named.group(1).replace("CMOS", "").strip() if named else None
    specs["front_af"] = True if re.search(r"Auto-?focus: Yes", front, re.I) else None

    # The page shows the Android version at launch. An older phone may have been
    # updated since, so anything under 16 stays "not confirmed" instead of failing.
    android = num(r"v(\d+)", cell("OS")[0])
    specs["android"] = android if android and android >= 16 else None
    specs["wifi"] = wifi_version(cell("Wifi Version")[0])
    bt = re.search(r"v(\d+(?:\.\d+)?)", cell("Bluetooth")[0])
    specs["bluetooth"] = bt.group(1) if bt else None
    ip = re.findall(r"IP[0-9X]{2}K?", cell("IP Rating")[0].upper())
    specs["ip"] = " / ".join(dict.fromkeys(ip)) or None
    specs["glass"] = re.sub(r"^GG\b", "Gorilla Glass", cell("Glass Type")[0]) or None
    mil = re.search(r"MIL-?STD-?810[GH]", page)
    specs["body"] = "MIL-STD-" + mil.group(0)[-4:] if mil else None
    return {k: v for k, v in specs.items() if v not in (None, "")}


def read_variants(page, base):
    """Links to the other RAM/storage versions: [(ram, storage, price, url)]."""
    out = []
    for path, text, price in re.findall(r'"url":"(/mobiles/[^"]+)","variantText":"([^"]+)"[^{}]*?"price":(\d+)', page):
        m = re.match(r"(\d+)\s*GB\s*(?:RAM\s*)?\+\s*(\d+)\s*(GB|TB)", text)
        if m:
            size = int(m.group(2)) * (1024 if m.group(3) == "TB" else 1)
            out.append((int(m.group(1)), size, int(price), urljoin(base, path)))
    return out


def read_offer(url, ram=None, storage=None):
    shop = shop_for(url)
    if not shop:
        raise FetchError("Only Amazon.in, Flipkart, 91mobiles and Smartprix links are supported")
    page = get(url)
    offer = read_amazon(page) if shop == "Amazon" else read_schema(page)
    if shop == "Smartprix":
        offer["specs"] = read_specs(page)
        got = offer["specs"].get("ram_gb"), offer["specs"].get("storage_gb")
    else:
        tab = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
        # Flipkart puts the RAM only in the page title, so read both.
        a, b = variant_in(offer["title"]), variant_in(strip_tags(tab.group(1)) if tab else "")
        got = a[0] or b[0], a[1] or b[1]
    if offer.get("preorder"):
        # Before launch the page shows a guessed price. Keep the specs, but never treat that as a real price.
        return {**offer, "price": None, "in_stock": None}
    # The price must belong to the same variant the rules are checked against.
    if (ram and got[0] != ram) or (storage and got[1] != storage):
        shown = " / ".join(f"{n} GB" if n else "unknown" for n in got)
        raise FetchError(f"The page does not clearly show the {ram} GB / {storage} GB variant (it shows {shown})")
    if offer["price"] is None and offer["in_stock"] is not False:
        raise FetchError("No price found on the page")
    return offer


# --- finding phones that are not tracked yet -------------------------------

SMARTPRIX = "https://www.smartprix.com/mobiles"
NEWS_URL = "https://www.gsmarena.com/rss-news-reviews.php3"
# Each list page shows at most 20 phones, so the budget is split into price bands.
BANDS = ("price-20000_to_32000", "price-32000_to_39000", "price-39000_to_45000")
LIST_URLS = [f"{SMARTPRIX}/{brand}-brand/{band}" for brand in rules.BRAND_ORDER for band in BANDS]


def brand_of(name):
    first = (name.split() or [""])[0].lower()
    return first if first in rules.BRAND_ORDER else None


def family(name):
    """One key for every spelling and variant: 'Vivo T5 Pro 5G (8GB RAM + 256GB)' -> 'vivot5pro'."""
    return re.sub(r"\b[45]g\b|[^a-z0-9+]", "", re.sub(r"\(.*", "", name.lower()))


def tidy_name(name):
    name = re.sub(r"\s*\(.*|\s+5G\b", "", name).strip()
    brand = brand_of(name)
    proper = {"iqoo": "iQOO", "vivo": "vivo", "oneplus": "OnePlus"}.get(brand, (brand or "").capitalize())
    return f"{proper} {name.split(' ', 1)[1]}" if brand and " " in name else name


def find_listed(page):
    """(name, url) of wanted-brand phones on a Smartprix list page."""
    return [(html.unescape(n["name"]), n["url"]) for n in json_ld(page)
            if n.get("additionalType") == "Product" and shop_for(str(n.get("url"))) == "Smartprix" and brand_of(str(n.get("name") or ""))]


def read_candidate(url, pause=lambda: None):
    """Read a phone's specs, price and stock for its cheapest variant with enough RAM and storage."""
    page = get(url)
    specs = read_specs(page)
    if not specs.get("ram_gb"):
        raise FetchError("No spec table on the page")
    if specs["ram_gb"] < 8 or specs.get("storage_gb", 256) < 256:
        fits = [v for v in read_variants(page, url) if v[0] >= 8 and v[1] >= 256]
        if fits:
            url = min(fits, key=lambda v: v[2])[3]
            pause()
            page = get(url)
            # Variant pages are often thinner, so keep what the main page already said.
            specs = {**specs, **read_specs(page)}
    offer = read_schema(page)
    return {**offer, "specs": specs, "url": url}


def find_news(page):
    """Launch headlines about wanted brands from the GSMArena feed."""
    out = []
    for item in re.findall(r"<item>(.*?)</item>", page, re.S):
        def tag(name):
            m = re.search(rf"<{name}>(.*?)</{name}>", item, re.S)
            return html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1))).strip() if m else ""
        title, link = tag("title"), tag("link")
        brands = r"\b(iqoo|vivo|pixel|galaxy|oneplus|oppo|realme)\b"
        event = r"launch|announce|official|unveil|arriv|debut|india|coming|date"
        skip = r"\b(watch|buds|tab|pad|tablet|laptop|tv)\b"
        if link.startswith("https://") and re.search(brands, title, re.I) and re.search(event, title, re.I) \
                and not re.search(skip, title, re.I):
            out.append((title, link))
    return out
