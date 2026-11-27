"""
Barcode → product details, via Open Food Facts (free, no key).

Only the barcode is sent. The lookup never raises: if Open Food Facts is down,
slow or doesn't know the product, the caller gets None and the user types the
name once (it is remembered afterwards).
"""
import logging
import re
from typing import Optional

import httpx

from app.services.ingredients import resolve
from app.utils.text import canonical_unit

logger = logging.getLogger(__name__)

_OFF_URL = "https://world.openfoodfacts.org/api/v2/product/{code}.json"
_OFF_FIELDS = "product_name,generic_name,brands,quantity,categories_tags"
# Open Food Facts asks API users to identify the app; no personal details here
_USER_AGENT = "RecipeSystem/1.0 (self-hosted; https://github.com/surajsubbu/recipe-system)"

_SIZE = re.compile(r"(?:(\d+)\s*[x×]\s*)?(\d+(?:[.,]\d+)?)\s*([a-zA-Zµ]+)")
# Convert to the units the pantry uses so a second pack merges into the same row
_TO_BASE = {"kg": ("g", 1000), "l": ("ml", 1000), "cl": ("ml", 10), "dl": ("ml", 100)}


def parse_pack_size(text: Optional[str]) -> tuple[Optional[float], Optional[str]]:
    """'500 g' → (500, 'g'); '1.5 L' → (1500, 'ml'); '6 x 330 ml' → (1980, 'ml')."""
    m = _SIZE.search(text or "")
    if not m:
        return None, None
    count = int(m.group(1)) if m.group(1) else 1
    amount = float(m.group(2).replace(",", ".")) * count
    unit = canonical_unit(m.group(3))
    if unit in _TO_BASE:
        unit, factor = _TO_BASE[unit]
        amount *= factor
    if unit is None:
        return amount, None
    return round(amount, 2), unit


_COMPANY = re.compile(
    r"\b(ltd|limited|inc|llc|plc|gmbh|b\.?v\.?|s\.?a\.?|s\.?p\.?a\.?|co|corp|corporation|company|foods?|group)\b\.?",
    re.IGNORECASE,
)


def best_brand(brands: Optional[str]) -> str:
    """First real brand in Open Food Facts' comma list; company names ("H J Heinz Foods UK Ltd") are skipped."""
    names = [b.strip() for b in (brands or "").split(",") if b.strip()]
    for b in names:
        if not _COMPANY.search(b):
            return b
    return ""


def _strip_brand_and_size(text: str, brand: str) -> str:
    out = text
    if brand:
        out = re.sub(re.escape(brand), " ", out, flags=re.IGNORECASE)
    out = re.sub(r"\b\d+(?:[.,]\d+)?\s*(?:kg|g|ml|cl|l|oz|lb)\b", " ", out, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", out).strip(" -,.").lower()


def product_label(product: dict) -> Optional[str]:
    """'Heinz' + 'Heinz Tomato Ketchup 500g' → 'Heinz Tomato Ketchup' — what was actually bought."""
    brand = best_brand(product.get("brands"))
    title = (product.get("product_name") or product.get("generic_name") or "").strip()
    title = re.sub(r"\b\d+(?:[.,]\d+)?\s*(?:kg|g|ml|cl|l|oz|lb)\b", " ", title, flags=re.IGNORECASE)
    title = re.sub(r"\s+", " ", title).strip(" -,.")
    if brand and brand.lower() not in title.lower():
        title = f"{brand} {title}".strip()
    return title[:200] or None


def pick_name(product: dict) -> tuple[str, Optional[str]]:
    """
    Pantry name and category for an Open Food Facts product. Prefers a name the
    ingredient dictionary knows ("Heinz Tomato Ketchup" → "ketchup"), then the
    most specific product category, and finally the cleaned-up product name.
    """
    brand = best_brand(product.get("brands"))
    generic = (product.get("generic_name") or "").strip()
    title = (product.get("product_name") or "").strip()

    candidates = [generic, _strip_brand_and_size(title, brand), title]
    # "Baked beans in tomato sauce" → also try "baked beans"
    candidates += [c.split(" in ")[0].strip() for c in list(candidates) if " in " in c.lower()]
    for tag in reversed(product.get("categories_tags") or []):    # most specific last in OFF
        candidates.append(tag.split(":", 1)[-1].replace("-", " "))

    for c in candidates:
        if c and (info := resolve(c)):
            return info.name, info.category

    fallback = _strip_brand_and_size(title or generic, brand)
    return fallback[:500], None


async def lookup_off(code: str) -> Optional[dict]:
    """Raw Open Food Facts product dict, or None if unknown or unreachable."""
    try:
        async with httpx.AsyncClient(timeout=6, headers={"User-Agent": _USER_AGENT}) as client:
            r = await client.get(_OFF_URL.format(code=code), params={"fields": _OFF_FIELDS})
        if r.status_code != 200:
            return None
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Open Food Facts lookup failed for %s: %s", code, exc)
        return None
    if data.get("status") != 1:
        return None
    product = data.get("product") or {}
    return product if (product.get("product_name") or product.get("generic_name")) else None
