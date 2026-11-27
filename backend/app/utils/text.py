"""
Deterministic text clean-up shared by the ingest pipeline and the one-off
data cleanup script: source URLs, units, tags, amounts, durations and titles.
"""
import html
import re
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

# ─── Source URLs ──────────────────────────────────────────────────────────────

_TRACKING_PARAMS = {
    "igsh", "igshid", "stkn", "si", "feature", "fbclid", "gclid", "mc_cid",
    "mc_eid", "ref_src",
}


def clean_source_url(url: str) -> str:
    """Drop tracking query params and fragments so the same link always compares equal."""
    try:
        p = urlparse(url.strip())
    except Exception:
        return url.strip()
    keep = []
    for k, v in parse_qsl(p.query, keep_blank_values=True):
        kl = k.lower()
        if kl.startswith("utm_") or kl in _TRACKING_PARAMS:
            continue
        keep.append((k, v))
    host = p.netloc.lower()
    path = p.path
    if host.endswith("instagram.com") and not path.endswith("/"):
        path += "/"
    return urlunparse((p.scheme.lower(), host, path, "", urlencode(keep), ""))


# ─── Units ────────────────────────────────────────────────────────────────────

_UNIT_ALIASES = {
    "teaspoon": "tsp", "teaspoons": "tsp", "tsps": "tsp", "t": "tsp",
    "tablespoon": "tbsp", "tablespoons": "tbsp", "tbsps": "tbsp", "tbs": "tbsp", "tbl": "tbsp",
    "cups": "cup", "c": "cup",
    "gram": "g", "grams": "g", "gr": "g", "gms": "g", "gm": "g",
    "kilogram": "kg", "kilograms": "kg", "kgs": "kg",
    "milliliter": "ml", "milliliters": "ml", "millilitre": "ml", "millilitres": "ml", "mls": "ml",
    "liter": "l", "liters": "l", "litre": "l", "litres": "l",
    "ounce": "oz", "ounces": "oz",
    "pound": "lb", "pounds": "lb", "lbs": "lb",
    "cloves": "clove", "pinches": "pinch", "pieces": "piece", "pcs": "piece", "pc": "piece",
    "sprigs": "sprig", "leaves": "leaf", "bunches": "bunch", "handfuls": "handful",
    "slices": "slice", "cans": "can", "tins": "can", "tin": "can", "packs": "pack",
    "packets": "pack", "packet": "pack", "heads": "head", "stalks": "stalk", "pods": "pod",
    # German receipts and packs: Stück = a bare count, Packung = pack
    "stk": None, "st": None, "stück": None, "stueck": None, "pck": "pack", "pckg": "pack",
    "inches": "inch", "dashes": "dash", "drops": "drop", "sticks": "stick",
    "whole": None, "nos": None, "no": None, "number": None,
}


def canonical_unit(unit: Optional[str]) -> Optional[str]:
    """'Cups' → 'cup', 'grams' → 'g', 'whole' → None (a bare count)."""
    if unit is None:
        return None
    u = unit.strip().lower().rstrip(".")
    if not u:
        return None
    return _UNIT_ALIASES.get(u, u)


# ─── Tags ─────────────────────────────────────────────────────────────────────

_TAG_SYNONYMS = {
    "eggs": "egg", "onepan": "one-pot", "one-pan": "one-pot", "onepot": "one-pot",
    "vegetables": "vegetable", "veggies": "vegetable", "potatoes": "potato",
    "onions": "onion", "lentil": "lentils", "chickpea": "chickpeas",
    "walnut": "walnuts", "tomatoes": "tomato", "curd": "yogurt",
    "quick-and-easy": "quick",
    "southindian": "south-indian", "northindian": "north-indian",
}
_DIET_TAGS = {"vegan", "vegetarian", "eggetarian", "gluten-free", "dairy-free"}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def canonical_tag(tag: str, title: Optional[str] = None) -> Optional[str]:
    """
    Lower-case, hyphenated, synonym-merged tag — or None if the tag should be
    dropped (empty, a whole dish name, or just the recipe title again).
    """
    slug = _slug(tag or "")
    if not slug:
        return None
    slug = _TAG_SYNONYMS.get(slug, slug)
    if slug in _DIET_TAGS:
        return slug
    if slug.count("-") >= 2:        # "paneer-butter-masala", "creamy-silken-tofu-sauce"
        return None
    if title and slug == _slug(title):
        return None
    return slug


# ─── Amounts ──────────────────────────────────────────────────────────────────

_VULGAR = {"½": .5, "⅓": 1 / 3, "⅔": 2 / 3, "¼": .25, "¾": .75, "⅕": .2, "⅛": .125, "⅜": .375, "⅝": .625, "⅞": .875}


def parse_amount(value) -> Optional[float]:
    """
    '1/2' → 0.5, '1 ½' → 1.5, '1-2' → 1.0 (lower bound), 3 → 3.0,
    'to taste' / '' / None → None.  Never raises.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    s = str(value).strip().lower()
    if not s:
        return None
    for ch, num in _VULGAR.items():
        s = s.replace(ch, f" {num}")
    s = s.replace(",", ".")
    # Range → lower bound
    s = re.split(r"\s*(?:-|–|—|to|or)\s*(?=\d)", s)[0]
    total, found = 0.0, False
    for part in s.split():
        m = re.fullmatch(r"(\d+)/(\d+)", part)
        if m and int(m.group(2)):
            total += int(m.group(1)) / int(m.group(2)); found = True
            continue
        m = re.fullmatch(r"\d*\.?\d+", part)
        if m:
            total += float(part); found = True
            continue
        if found:
            break
    return round(total, 3) if found and total > 0 else None


# ─── Durations ────────────────────────────────────────────────────────────────

_UNIT_SECONDS = {"s": 1, "sec": 1, "second": 1, "m": 60, "min": 60, "minute": 60, "h": 3600, "hr": 3600, "hour": 3600}
_DURATION_RX = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:(?:-|–|to)\s*\d+(?:\.\d+)?\s*)?"
    r"(seconds?|secs?|minutes?|mins?|hours?|hrs?)\b",
    re.IGNORECASE,
)


def parse_duration_seconds(text: str) -> Optional[int]:
    """
    First duration mentioned in a step: 'simmer for 10 minutes' → 600,
    'cook 5-10 mins' → 300 (lower bound). Ignores anything over 6 hours.
    """
    if not text:
        return None
    m = _DURATION_RX.search(text)
    if not m:
        return None
    unit = m.group(2).lower().rstrip("s")
    unit = {"sec": "sec", "second": "second", "min": "min", "minute": "minute", "hr": "hr", "hour": "hour"}.get(unit, unit)
    secs = int(float(m.group(1)) * _UNIT_SECONDS.get(unit, 60))
    return secs if 0 < secs <= 6 * 3600 else None


def parse_minutes(value) -> Optional[int]:
    """30 → 30, '30 minutes' → 30, '1 hr 15 min' → 75, 'PT1H30M' → 90."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if 0 < value < 24 * 60 else None
    s = str(value).strip().upper()
    iso = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:\d+S)?", s)
    if iso and (iso.group(1) or iso.group(2)):
        mins = int(iso.group(1) or 0) * 60 + int(iso.group(2) or 0)
        return mins or None
    s = s.lower()
    hours = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\b", s)
    mins = re.search(r"(\d+)\s*(?:m|min|mins|minute|minutes)\b", s)
    if hours or mins:
        total = int(float(hours.group(1)) * 60 if hours else 0) + int(mins.group(1) if mins else 0)
        return total or None
    n = re.match(r"\d+", s)
    return int(n.group()) if n and 0 < int(n.group()) < 24 * 60 else None


# ─── Titles ───────────────────────────────────────────────────────────────────

_SMALL_WORDS = {"a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to", "with", "ki", "ka", "ke"}


def _cap(word: str) -> str:
    """Capitalise the first letter, skipping leading punctuation like '(' or '"'."""
    for i, ch in enumerate(word):
        if ch.isalpha():
            return word[:i] + ch.upper() + word[i + 1:]
    return word


def tidy_title(title: str) -> str:
    """
    Decode HTML entities ('&amp;' → '&'), collapse whitespace, and title-case
    titles that arrive ALL CAPS or all lower case; mixed case is left alone.
    """
    t = re.sub(r"\s+", " ", html.unescape(title or "").strip())[:500]
    letters = [c for c in t if c.isalpha()]
    if not letters or not (all(c.isupper() for c in letters) or all(c.islower() for c in letters)):
        return t
    words = t.lower().split(" ")
    out = [
        w if (i and w in _SMALL_WORDS) else _cap(w)
        for i, w in enumerate(words)
    ]
    return " ".join(out)


# ─── Free-text shopping items ─────────────────────────────────────────────────

_KNOWN_UNITS = set(_UNIT_ALIASES) | {
    "tsp", "tbsp", "cup", "g", "kg", "ml", "l", "oz", "lb", "clove", "pinch",
    "piece", "sprig", "leaf", "bunch", "handful", "slice", "can", "pack", "head",
    "stalk", "pod", "inch", "dash", "drop", "stick", "bottle", "jar", "box", "bag", "dozen",
}
_ITEM_RX = re.compile(
    r"^\s*(?P<amount>\d+(?:[.,]\d+)?(?:\s*/\s*\d+)?(?:\s+\d+/\d+)?|[½⅓⅔¼¾⅛])"
    r"\s*(?P<unit>[a-zA-Z]+\.?)?\s+(?P<name>.+)$"
)


def parse_item_line(text: str) -> tuple[str, Optional[float], Optional[str]]:
    """
    '2 cups milk' → ('milk', 2.0, 'cup'); '500g paneer' → ('paneer', 500.0, 'g');
    '3 onions' → ('onions', 3.0, None); 'toilet paper' → ('toilet paper', None, None).
    """
    text = re.sub(r"\s+", " ", (text or "").strip())
    m = _ITEM_RX.match(text)
    if not m:
        return text, None, None
    amount = parse_amount(m.group("amount"))
    unit_raw = (m.group("unit") or "").rstrip(".")
    name = m.group("name").strip()
    if unit_raw and unit_raw.lower() not in _KNOWN_UNITS:
        # "3 red onions" — the word after the number is part of the name
        name = f"{unit_raw} {name}"
        unit_raw = ""
    if name.lower().startswith("of "):
        name = name[3:]
    return name, amount, canonical_unit(unit_raw) if unit_raw else None
