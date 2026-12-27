"""Must-have rules and ranking, straight from docs/phone-specifications.md.

Every rule gives one of three answers: "pass", "fail" or "unknown". A spec that
is missing is always "unknown" ("not confirmed" on screen), never a guess.
"""
import re

BUDGET = 45000
MIN_ANTUTU = 1_000_000

EXCLUDED_BRANDS = {
    "redmi": "Not wanted", "xiaomi": "Not wanted", "poco": "Not wanted",
    "apple": "Price too high, and prefers Android",
    "nothing": "Has heard of OS problems", "cmf": "Nothing sub-brand",
    "infinix": "Not confident in quality", "tecno": "Not confident in quality",
    "lava": "Not confident in quality", "honor": "Not wanted", "motorola": "Not wanted",
}
# Oppo and Realme share the last place.
BRAND_ORDER = {"iqoo": 0, "vivo": 1, "google": 2, "samsung": 3, "oneplus": 4, "oppo": 5, "realme": 5}
BRAND_NOTES = {
    "samsung": "Optional brand: concerns about price and Exynos",
    "oneplus": "Doubtful brand: green line screen problem",
}
RAM_TYPES = ("LPDDR4X", "LPDDR5", "LPDDR5X")


def is_sony(sensor):
    """IMX and LYT/LYTIA are Sony's own sensor names, and pages often drop the word Sony."""
    return bool(re.search(r"\bsony\b|\bimx\s?\d|\blyt", sensor or "", re.I))


def ip_ratings(text):
    """'IP68 / IP69K' -> [(6, 8), (6, 9)]. An X digit means untested (-1)."""
    out = []
    for dust, water in re.findall(r"IP([0-9X])([0-9X])", (text or "").upper()):
        out.append((-1 if dust == "X" else int(dust), -1 if water == "X" else int(water)))
    return out


def water_digit(text):
    """Best water digit among the ratings that are also dust-tight."""
    return max([w for d, w in ip_ratings(text) if d == 6], default=None)


def ufs_version(text):
    m = re.search(r"UFS\s*(\d+(?:\.\d+)?)", text or "", re.I)
    return float(m.group(1)) if m else None


def bt_version(value):
    """Compare as (major, minor) so 5.10 would beat 5.2."""
    m = re.search(r"(\d+)(?:\.(\d+))?", str(value or ""))
    return (int(m.group(1)), int(m.group(2) or 0)) if m else None


def check(specs, price, stock):
    """Return the rule list. `stock` is True, False or None (not confirmed)."""
    s = specs
    rows = []

    def rule(key, label, need, value, ok):
        known = value is not None and value != ""
        rows.append({"key": key, "label": label, "need": need, "value": value if known else None,
                     "status": "unknown" if not known else ("pass" if ok(value) else "fail")})

    def one_of(*names):
        return lambda v: str(v).lower() in [n.lower() for n in names]

    rule("price", "Price", "₹45,000 or less", price, lambda v: v <= BUDGET)
    rule("antutu", "AnTuTu score", "Above 10,00,000", s.get("antutu"), lambda v: v > MIN_ANTUTU)
    rule("ram_gb", "RAM size", "8 GB or more", s.get("ram_gb"), lambda v: v >= 8)
    rule("ram_type", "RAM type", "LPDDR4X, 5 or 5X", s.get("ram_type"), one_of(*RAM_TYPES))
    rule("storage_gb", "Storage size", "256 GB or more", s.get("storage_gb"), lambda v: v >= 256)
    rule("storage_type", "Storage type", "UFS 3.1 or newer", s.get("storage_type"),
         lambda v: (ufs_version(v) or 0) >= 3.1)
    rule("battery_mah", "Battery", "6000 mAh or more", s.get("battery_mah"), lambda v: v >= 6000)
    rule("battery_type", "Battery type", "Lithium-ion or silicon-carbon", s.get("battery_type"),
         one_of("Lithium-ion", "Silicon-carbon", "Lithium-ion or silicon-carbon"))
    rule("charging_w", "Fast charging", "Any wattage", s.get("charging_w"), lambda v: v > 10)
    rule("display_type", "Display type", "AMOLED", s.get("display_type"), lambda v: "AMOLED" in str(v).upper())
    rule("display_shape", "Display shape", "Flat", s.get("display_shape"), one_of("Flat"))
    rule("main_sensor", "Main camera", "Sony sensor", s.get("main_sensor"), is_sony)
    rule("ois", "Main camera OIS", "Yes", s.get("ois"), lambda v: v is True)
    rule("android", "Android version", "16 or newer", s.get("android"), lambda v: v >= 16)
    rule("os_updates", "OS updates", "3 years or more", s.get("os_updates"), lambda v: v >= 3)
    ip = s.get("ip") if ip_ratings(s.get("ip")) else None
    rule("ip_dust", "Dust rating", "IP6x", ip, lambda v: any(d == 6 for d, _ in ip_ratings(v)))
    rule("ip_water", "Water rating", "IPx7 or higher", ip, lambda v: any(w >= 7 for _, w in ip_ratings(v)))
    rule("wifi", "Wi-Fi", "Wi-Fi 6 or newer", s.get("wifi"), lambda v: v >= 6)
    rule("bluetooth", "Bluetooth", "5.2 or newer", bt_version(s.get("bluetooth")) and s.get("bluetooth"),
         lambda v: bt_version(v) >= (5, 2))
    rule("stock", "Availability", "In stock", stock, lambda v: v is True)
    return rows


def verdict(brand, rows):
    """match: all pass. reject: something fails. check: nothing fails, something is unknown."""
    if brand.lower() in EXCLUDED_BRANDS or any(r["status"] == "fail" for r in rows):
        return "reject"
    return "check" if any(r["status"] == "unknown" for r in rows) else "match"


GLASS = [("armor", 5), ("victus 2", 4), ("victus", 3), ("7i", 2)]


def score(brand, s):
    """0-100. AnTuTu carries the most weight; unknown specs earn nothing."""
    parts = []

    def add(label, got, out_of, note):
        parts.append({"label": label, "points": round(got, 1), "max": out_of, "note": note})

    nc = "not confirmed"
    antutu = s.get("antutu")
    add("AnTuTu", 40 * min(1, max(0, ((antutu or 0) - 1e6) / 2e6)), 40, antutu or nc)
    pos = BRAND_ORDER.get(brand.lower())
    add("Brand order", 20 * (1 - pos / 6) if pos is not None else 0, 20, brand)
    cpu = (s.get("processor") or "").lower()
    add("Processor", 10 if "snapdragon" in cpu or "dimensity" in cpu else 4 if "exynos" in cpu else 0,
        10, s.get("processor") or nc)
    bt = (s.get("battery_type") or "").lower()
    add("Battery type", 7 if bt == "silicon-carbon" else 3 if bt == "lithium-ion" else 0, 7, s.get("battery_type") or nc)
    add("Water rating", {9: 7, 8: 4.5, 7: 2}.get(water_digit(s.get("ip")), 0), 7, s.get("ip") or nc)
    glass = s.get("glass")
    add("Screen glass", next((p for n, p in GLASS if n in (glass or "").lower()), 1 if glass else 0), 5, glass or nc)
    body = (s.get("body") or "").upper()
    add("Body toughness", 4 if "810H" in body else 2.5 if "810G" in body else 0, 4, s.get("body") or nc)
    front = s.get("front_sensor")
    add("Front camera", 3 if is_sony(front) else 0, 3, front or nc)
    v = bt_version(s.get("bluetooth"))
    add("Bluetooth 6.0", 2 if v and v >= (6, 0) else 0, 2, s.get("bluetooth") or nc)

    def yes_no(value):
        return nc if value is None else "Yes" if value else "No"

    add("NFC", 1 if s.get("nfc") else 0, 1, yes_no(s.get("nfc")))
    add("Front autofocus", 1 if s.get("front_af") else 0, 1, yes_no(s.get("front_af")))
    return round(sum(p["points"] for p in parts), 1), parts
