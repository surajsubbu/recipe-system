"""
Normalizer agent — takes raw ingredient names and returns:
  • normalized_name  — canonical, lowercase form            (e.g. "cumin seeds")
  • category         — shopping category slug               (e.g. "whole_spices")
  • parent           — family on the shopping list, or None (e.g. "cheese" for "feta")

Known ingredients are resolved from the curated dictionary
(app/data/ingredients.json via app.services.ingredients). Only unknown names
go to the BALANCED model, in batches of 30.
"""
import json
import logging
import re
from dataclasses import dataclass

from app.agents.openrouter import BALANCED_MODEL, chat_complete
from app.services.ingredients import CATEGORIES, lookup, resolve, valid_category

logger = logging.getLogger(__name__)

# ─── Data classes ─────────────────────────────────────────────────────────────

@dataclass
class NormalizationResult:
    original_name: str
    normalized_name: str
    category: str
    parent: str | None = None


# ─── Grocery categories ───────────────────────────────────────────────────────

GROCERY_CATEGORIES = list(CATEGORIES)

_CATEGORIES_STR = "\n".join(
    f"  - {slug}: {meta['label']}" for slug, meta in CATEGORIES.items()
)

_BATCH_SIZE = 30

# ─── Normalisation prompt ─────────────────────────────────────────────────────

_PROMPT_TEMPLATE = """\
Normalize these ingredient names for a shopping list. The kitchen cooks a lot
of Indian food, so use Indian ingredient knowledge (dals, masalas, tempering spices).

For each ingredient:
1. Give a canonical lowercase name without amounts, preparation notes or brands.
   Keep the FORM when it changes what you buy:
   - "cumin seeds" and "cumin powder" are different; "coriander leaves" and
     "coriander powder" are different; "dried red chilli" and "chilli powder" are different.
   - Keep plant-based markers: "soy yogurt", "vegan cream", "oat milk" (never just "yogurt"/"cream"/"milk").
   - Spell chilli with two l's.
   - Names in German (or another European language), e.g. from supermarket labels, become the
     English name: "Bio Vollmilch 3,5%" → "milk", "Zwiebeln" → "onion". Indian names such as
     paneer, ghee, atta or jeera stay as they are.
   Examples: "2 large cloves garlic, minced" → "garlic"; "Heinz tomato ketchup" → "ketchup".

2. Give the parent: the generic family you'd group it under on a shopping list,
   or null if it is already generic. Never replace the specific name with it.
   Examples: "feta cheese" → "cheese"; "basmati rice" → "rice"; "sesame oil" → "oil"; "garlic" → null.

3. Assign ONE category slug from:
{categories}
   Water, salt, sugar and cooking oil are "basics". Stock/broth is "condiments".

Return a JSON array with one object per ingredient:
[
  {{"original": "<original name exactly as given>", "normalized": "<canonical name>", "parent": "<family or null>", "category": "<slug>"}},
  ...
]

Return ONLY the JSON array — no prose, no markdown fences.

Ingredients to normalize:
{ingredients}
"""


# ─── Public API ───────────────────────────────────────────────────────────────

def normalize_ingredients(ingredient_names: list[str]) -> list[NormalizationResult]:
    """
    Normalize ingredient names and assign shopping categories.

    Dictionary hits are resolved locally; the rest go to the LLM in batches
    of 30. Falls back gracefully on any API or parsing failure. Results are
    returned in input order.
    """
    if not ingredient_names:
        return []

    resolved: dict[str, NormalizationResult] = {}
    unknown: list[str] = []
    for name in ingredient_names:
        hit = resolve(name)
        if hit:
            resolved[name] = NormalizationResult(name, hit.name, hit.category, hit.parent)
        elif name not in unknown:
            unknown.append(name)

    for i in range(0, len(unknown), _BATCH_SIZE):
        for result in _normalize_batch(unknown[i : i + _BATCH_SIZE]):
            resolved[result.original_name] = result
    if unknown:
        logger.info("Normalizer: %d name(s) not in dictionary: %s", len(unknown), unknown)

    return [resolved[name] for name in ingredient_names]


# ─── Internal helpers ────────────────────────────────────────────────────────

def _normalize_batch(names: list[str]) -> list[NormalizationResult]:
    """Send one batch of names to the model and parse the response."""
    numbered = "\n".join(f"{i + 1}. {n}" for i, n in enumerate(names))
    prompt = _PROMPT_TEMPLATE.format(
        categories=_CATEGORIES_STR,
        ingredients=numbered,
    )

    try:
        raw = chat_complete(
            model=BALANCED_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=2048,
        )
        parsed = _extract_json_array(raw)
    except Exception as exc:
        logger.warning("Normalizer batch failed (%s) — using fallback", exc)
        return _fallback(names)

    by_original: dict[str, dict] = {}
    for position, item in enumerate(parsed):
        if not isinstance(item, dict):
            continue
        key = str(item.get("original", "")).strip().lower()
        if not key and position < len(names):
            key = names[position].lower()      # model omitted "original"
        by_original.setdefault(key, item)

    results: list[NormalizationResult] = []
    for original in names:
        item = by_original.get(original.strip().lower())
        if not item:
            results.append(_fallback([original])[0])
            continue
        normalized_name = (item.get("normalized") or original).lower().strip()
        # The model's canonical name may itself be a dictionary entry
        hit = resolve(normalized_name)
        if hit:
            results.append(NormalizationResult(original, hit.name, hit.category, hit.parent))
            continue
        category = valid_category(item.get("category"))
        if category == "other":
            category = _keyword_categorize(normalized_name)
        results.append(NormalizationResult(original, normalized_name, category, _parent_name(item.get("parent"), normalized_name)))
    return results


def _parent_name(parent, name: str) -> str | None:
    """The model's family name as given (dictionary aliases are too specific to map onto); None if it repeats the name."""
    p = str(parent or "").lower().strip()
    if not p or p in ("null", "none") or p == name:
        return None
    return p


def _extract_json_array(raw: str) -> list:
    """Extract and parse the first JSON array from a string."""
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return data
    except json.JSONDecodeError:
        pass
    match = re.search(r"\[.*?\](?=\s*$)|\[.*\]", raw.strip(), re.DOTALL)
    if match:
        return json.loads(match.group())
    raise ValueError("No JSON array found in response")


def _fallback(names: list[str]) -> list[NormalizationResult]:
    """Return minimal normalizations without AI when the API call fails."""
    return [
        NormalizationResult(
            original_name=n,
            normalized_name=n.lower().strip(),
            category=_keyword_categorize(n),
        )
        for n in names
    ]


# ─── Deterministic fallback categorization ────────────────────────────────────

_FALLBACK_RULES: list[tuple[str, str]] = [
    (r"\b(chicken|beef|pork|lamb|mutton|turkey|bacon|sausage|ham|fish|salmon|tuna|prawn|shrimp|crab)\b", "meat_fish"),
    (r"\b(dal|lentils?|beans?|chickpeas?|chana|rajma)\b", "legumes"),
    (r"\b(rice|flour|pasta|noodles?|bread|oats|semolina|rava|atta|quinoa)\b", "grains"),
    (r"\b(seeds?|pods?|whole)\b", "whole_spices"),
    (r"\b(powder|masala|ground)\b", "ground_spices"),
    (r"\b(nuts?|almonds?|cashews?|pistachios?|raisins?)\b", "nuts"),
    (r"\b(sauce|paste|vinegar|syrup|stock|broth|chutney|pickle|ketchup)\b", "condiments"),
    (r"\b(vegan|tofu|tempeh|soy|oat milk|plant)\b", "plant_based"),
    (r"\b(milk|cheese|cream|yogurt|curd|butter|ghee|paneer|eggs?)\b", "dairy"),
    (r"\b(leaves|herbs?)\b", "herbs"),
    (r"\bfrozen\b", "frozen"),
]


def _keyword_categorize(name: str) -> str:
    """Deterministic category when the dictionary and the model can't help. Returns 'other' if no rule matches."""
    info = lookup(name)
    if info:
        return info.category
    lower = name.lower()
    for pattern, category in _FALLBACK_RULES:
        if re.search(pattern, lower):
            return category
    return "other"
