"""
Ingredient dictionary: canonical names, shopping categories, icons and diet flags.

The curated list lives in app/data/ingredients.json. Lookups are deterministic
so the same ingredient always lands in the same category with the same icon;
only names the dictionary doesn't know are sent to the LLM normalizer.
"""
import json
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "ingredients.json"
_SHELF_LIFE_FILE = Path(__file__).resolve().parent.parent / "data" / "shelf_life.json"

# Shopping-trip order. The frontend mirrors slugs, labels and colours (lib/utils.ts).
CATEGORIES: dict[str, dict] = {
    "vegetables":    {"label": "Vegetables",                   "icon": "🥬"},
    "herbs":         {"label": "Fresh herbs & aromatics",      "icon": "🌿"},
    "fruit":         {"label": "Fruit",                        "icon": "🍎"},
    "dairy":         {"label": "Dairy & eggs",                 "icon": "🥛"},
    "plant_based":   {"label": "Plant-based & tofu",           "icon": "🌱"},
    "meat_fish":     {"label": "Meat & fish",                  "icon": "🍖"},
    "legumes":       {"label": "Dals, beans & legumes",        "icon": "🫘"},
    "grains":        {"label": "Rice, grains & flour",         "icon": "🌾"},
    "whole_spices":  {"label": "Whole spices",                 "icon": "🌰"},
    "ground_spices": {"label": "Ground spices & masalas",      "icon": "🥄"},
    "nuts":          {"label": "Nuts & dried fruit",           "icon": "🥜"},
    "condiments":    {"label": "Sauces, sweeteners & condiments", "icon": "🫙"},
    "frozen":        {"label": "Frozen",                       "icon": "🧊"},
    "basics":        {"label": "Basics",                       "icon": "🧂"},
    "other":         {"label": "Other",                        "icon": "🛒"},
}


@dataclass(frozen=True)
class IngredientInfo:
    canonical: str
    category: str
    icon: str
    parent: Optional[str] = None   # family on the shopping list, e.g. "cheese" for "feta"
    egg: bool = False
    meat: bool = False
    fish: bool = False
    honey: bool = False


# ─── Loading ──────────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _index() -> dict[str, IngredientInfo]:
    """name-or-alias → IngredientInfo"""
    raw = json.loads(_DATA_FILE.read_text(encoding="utf-8"))["ingredients"]
    index: dict[str, IngredientInfo] = {}
    for canonical, entry in raw.items():
        # Children inherit category, icon and diet flags from their parent entry
        parent = entry.get("parent")
        base = {**raw[parent], **entry} if parent else entry
        info = IngredientInfo(
            canonical=canonical,
            category=base["category"],
            icon=base["icon"],
            parent=parent,
            egg=base.get("egg", False),
            meat=base.get("meat", False),
            fish=base.get("fish", False),
            honey=base.get("honey", False),
        )
        for name in [canonical, *entry.get("aliases", [])]:
            index[name.lower()] = info
    return index


# ─── Name cleaning ────────────────────────────────────────────────────────────

_DESCRIPTORS = re.compile(
    r"\b(finely|roughly|coarsely|thinly|freshly|chopped|minced|sliced|diced|grated|"
    r"crushed|crumbled|shredded|pounded|peeled|deseeded|halved|cubed|soaked( overnight)?|rinsed|drained|"
    r"fresh|large|small|medium|big|heaped|heaping|level|optional|to taste|as needed|"
    r"for garnish(ing)?|of choice|organic|good quality|cooked|raw|dry|dried)\b"
)


def _candidates(name: str) -> list[str]:
    """Increasingly aggressive clean-ups of an ingredient name, most faithful first."""
    n = re.sub(r"\s+", " ", name.lower().strip())
    out = [n]
    no_paren = re.sub(r"\s*\([^)]*\)", "", n).strip()
    out.append(no_paren)
    out.extend(p.strip() for p in re.findall(r"\(([^)]*)\)", n))
    out.append(no_paren.split(",")[0].strip())
    stripped = re.sub(r"\s+", " ", _DESCRIPTORS.sub(" ", out[-1])).strip(" ,-")
    out.append(stripped)
    seen, result = set(), []
    for c in out:
        if c and c not in seen:
            seen.add(c)
            result.append(c)
    return result


def _plural_variants(text: str) -> list[str]:
    variants = [text]
    if text.endswith("ies"):
        variants.append(text[:-3] + "y")
    if text.endswith("es"):
        variants.append(text[:-2])
    if text.endswith("s"):
        variants.append(text[:-1])
    else:
        variants.append(text + "s")
    return variants


# ─── Public API ───────────────────────────────────────────────────────────────

def _match(name: str) -> Optional[tuple[IngredientInfo, Optional[str]]]:
    """
    (entry, specific_name). specific_name is None for an exact name/alias hit,
    or the cleaned candidate when only its tail matched ("feta cheese" → cheese).
    """
    if not name or not name.strip():
        return None
    index = _index()
    candidates = _candidates(name)
    for cand in candidates:
        for variant in _plural_variants(cand):
            if variant in index:
                return index[variant], None
    for cand in reversed(candidates):           # most cleaned first: it becomes the specific name
        words = cand.split(" ")
        for start in range(1, len(words)):       # longest suffix first
            tail = " ".join(words[start:])
            for variant in _plural_variants(tail):
                if variant in index:
                    return index[variant], cand
    return None


def lookup(name: str) -> Optional[IngredientInfo]:
    """
    Find an ingredient in the dictionary. Tries exact names/aliases on each
    cleaned candidate, then the longest dictionary name that ends the
    candidate ("large red onion" → onion; "egg noodles" → no match).
    Used for diet tagging, where the family is what matters.
    """
    m = _match(name)
    return m[0] if m else None


@dataclass(frozen=True)
class Resolved:
    name: str
    parent: Optional[str]
    category: str
    icon: str


def resolve(name: str) -> Optional[Resolved]:
    """
    The name to put on a shopping list, plus its family. Unlike lookup(), a
    tail match keeps the specific name: "feta cheese" → (feta cheese, parent
    cheese), not "cheese". Plant-based variants ("cashew milk") are left for
    the LLM rather than filed under the dairy entry they end in.
    """
    m = _match(name)
    if not m:
        return None
    info, specific = m
    if specific is None:
        return Resolved(info.canonical, info.parent, info.category, info.icon)
    if _PLANT_MARKERS.search(specific) and info.category != "plant_based":
        return None
    if " or " in f" {specific} ":       # "basil or parsley" — no single specific to keep
        return Resolved(info.canonical, info.parent, info.category, info.icon)
    return Resolved(specific, info.parent or info.canonical, info.category, info.icon)


def category_icon(category: Optional[str]) -> str:
    return CATEGORIES.get(category or "other", CATEGORIES["other"])["icon"]


def icon_for(normalized_name: Optional[str], category: Optional[str], parent: Optional[str] = None) -> str:
    """Icon shown next to an ingredient: its own icon, else its family's, else its category's."""
    index = _index()
    info = index.get((normalized_name or "").lower().strip()) or index.get((parent or "").lower().strip())
    return info.icon if info else category_icon(category)


def valid_category(category: Optional[str]) -> str:
    c = (category or "").strip().lower().replace(" ", "_").replace("&", "and")
    return c if c in CATEGORIES else "other"


# ─── Shelf life ───────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _shelf_life() -> dict:
    return json.loads(_SHELF_LIFE_FILE.read_text(encoding="utf-8"))


def estimate_shelf_life(
    name: Optional[str],
    category: Optional[str],
    tags: tuple[str, ...] = (),
) -> Optional[int]:
    """
    Rough days a product keeps after you buy it, or None when we have no idea.
    Only a suggestion for the pantry's expiry field. Order: product tags
    ("canned", "frozen"), then the ingredient or its family, then its category.
    """
    data = _shelf_life()
    for key, days in data["tag_days"].items():
        if any(key in t.lower() for t in tags):
            return days
    n = (name or "").lower().strip()
    if n:
        info = resolve(n)
        for candidate in (n, info.name if info else None, info.parent if info else None):
            if candidate and candidate in data["name_days"]:
                return data["name_days"][candidate]
    return data["category_days"].get(category or "")


# ─── Diet tags ────────────────────────────────────────────────────────────────

DIET_TAGS = {"vegan", "vegetarian", "eggetarian", "non-vegetarian", "gluten-free", "dairy-free"}

_MEAT_WORDS = re.compile(
    r"\b(gelatin|gelatine|lard|tallow|suet|anchov\w*|fish sauce|oyster sauce|worcestershire|"
    r"bone broth|chicken (stock|broth)|beef (stock|broth)|bacon|pancetta|chorizo)\b"
)
_EGG_WORDS = re.compile(r"\beggs?\b(?!plant)")
_PLANT_MARKERS = re.compile(r"\b(vegan|soy|oat|almond|coconut|plant|dairy-free|non-dairy|cashew)\b")


def diet_tags(ingredients: list[tuple[str, Optional[str], Optional[str]]]) -> set[str]:
    """
    Diet tags from a recipe's ingredients, given as (name, normalized_name, category).

    Rules (Suraj's kitchen): eggs are NOT vegetarian.
      vegetarian  — no meat, fish or eggs
      eggetarian  — eggs, but no meat or fish
      vegan       — vegetarian, and no dairy or honey (also tagged vegetarian)
    Returns an empty set for recipes with meat or fish.
    """
    meat = fish = egg = dairy = honey = False
    for name, normalized, category in ingredients:
        text = f"{(name or '').lower()} {(normalized or '').lower()}"
        info = lookup(normalized or "") or lookup(name or "")
        plant_based = bool(_PLANT_MARKERS.search(text)) or (info and info.category == "plant_based")
        if info:
            meat |= info.meat or (info.category == "meat_fish" and not info.fish)
            fish |= info.fish
            egg |= info.egg
            honey |= info.honey
            dairy |= info.category == "dairy" and not info.egg and not plant_based
        else:
            meat |= category == "meat_fish"
            dairy |= category == "dairy" and not plant_based and not _EGG_WORDS.search(text)
            egg |= bool(_EGG_WORDS.search(text))
            honey |= "honey" in text
        meat |= bool(_MEAT_WORDS.search(text))

    if meat or fish:
        return set()
    if egg:
        return {"eggetarian"}
    if dairy or honey:
        return {"vegetarian"}
    return {"vegan", "vegetarian"}
