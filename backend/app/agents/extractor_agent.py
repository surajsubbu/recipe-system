"""
Extractor agent — turns raw or partially structured data into a clean
RecipeData object.

Two entry points:
  from_structured(data, source_url)
    Used when recipe-scrapers returned structured data.
    Avoids a smart-model call — only uses the FAST model to parse
    ingredient strings like "2 cups all-purpose flour, sifted".

  from_text(text, source_url, title_hint)
    Used for YouTube transcripts or pages that recipe-scrapers couldn't
    parse. Sends up to 8 000 chars to the SMART model
    with a strict JSON schema prompt.
"""
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from app.agents.openrouter import FAST_MODEL, SMART_MODEL, chat_complete
from app.utils.text import (
    canonical_tag,
    canonical_unit,
    parse_amount,
    parse_duration_seconds,
    parse_minutes,
    tidy_title,
)

logger = logging.getLogger(__name__)

# ─── Data classes ─────────────────────────────────────────────────────────────

@dataclass
class IngredientData:
    name: str
    amount: Optional[float] = None
    unit: Optional[str] = None
    section: Optional[str] = None


@dataclass
class StepData:
    order: int
    instruction: str
    timer_seconds: Optional[int] = None
    video_timestamp_seconds: Optional[int] = None
    section: Optional[str] = None


@dataclass
class RecipeData:
    title: str
    description: Optional[str] = None
    source_url: Optional[str] = None
    secondary_source_url: Optional[str] = None
    image_url: Optional[str] = None
    cook_time: Optional[int] = None   # minutes
    prep_time: Optional[int] = None   # minutes
    servings: Optional[int] = None
    cuisine: Optional[str] = None
    difficulty: Optional[str] = None           # easy | medium | hard
    calories_per_serving: Optional[int] = None  # model estimate
    transcript: Optional[str] = None   # video transcript (YouTube recipes)
    ingredients: list[IngredientData] = field(default_factory=list)
    steps: list[StepData] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)


# ─── Helpers ──────────────────────────────────────────────────────────────────

class RecipeIncompleteError(ValueError):
    """The source didn't contain a usable recipe (no ingredients or steps)."""


_SEE_ELSEWHERE = re.compile(
    r"\b(full recipe|recipe (is )?(on|at|in) (the |my )?(blog|website|link|bio)|link in (the )?bio|"
    r"according to the (full )?recipe)\b",
    re.IGNORECASE,
)


def validate_recipe(recipe: "RecipeData") -> None:
    """Raise RecipeIncompleteError instead of saving an empty or placeholder recipe."""
    if not recipe.ingredients:
        raise RecipeIncompleteError("No ingredients found — this link doesn't seem to contain a full recipe.")
    if not recipe.steps:
        raise RecipeIncompleteError("No cooking steps found — this link doesn't seem to contain a full recipe.")
    if len(recipe.steps) <= 1 and _SEE_ELSEWHERE.search(recipe.steps[0].instruction):
        raise RecipeIncompleteError(
            "The post only points to a recipe elsewhere (blog/bio link). Import that page instead."
        )


def _parse_servings(raw: Any) -> Optional[int]:
    """'4 servings' → 4, '4–6' → 4 (lower bound), 'makes 24 cookies' → None."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(raw) if 0 < raw <= 50 else None
    text = str(raw).lower()
    nums = re.findall(r"\d+", text)
    if not nums:
        return None
    n = int(nums[0])
    # Yields of pieces (cookies, buns, slices…) are not servings
    if re.search(r"\b(cookies?|pieces?|pcs|muffins?|buns?|slices?|bars?|balls?|ladoos?|laddus?)\b", text) and n > 12:
        return None
    return n if 0 < n <= 50 else None


def _clean_tags(raw_tags: Any, title: str) -> list[str]:
    tags = []
    for t in raw_tags or []:
        tag = canonical_tag(str(t), title) if t else None
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def _difficulty(raw: Any) -> Optional[str]:
    d = str(raw or "").strip().lower()
    return d if d in ("easy", "medium", "hard") else None


def _calories(raw: Any) -> Optional[int]:
    kcal = parse_amount(raw)
    return int(round(kcal)) if kcal and 20 <= kcal <= 3000 else None


def _split_instructions(raw_instructions: str) -> list[str]:
    """Split a wall of instruction text into individual steps."""
    # Try numbered list first: "1. ...", "Step 1:", "1)"
    numbered = re.split(r"\n\s*(?:\d+[\.\)]\s*|Step\s+\d+\s*[:\-]\s*)", raw_instructions, flags=re.IGNORECASE)
    steps = [s.strip() for s in numbered if s.strip()]
    if len(steps) > 1:
        return steps
    # Fallback: split on double-newline
    paras = [p.strip() for p in raw_instructions.split("\n\n") if p.strip()]
    return paras if len(paras) > 1 else [raw_instructions.strip()]


def _extract_json(raw: str) -> Any:
    """Extract and parse the first JSON object or array from a string.

    Handles:
      - Markdown code fences
      - Truncated JSON (finish_reason=length) by appending missing brackets
    """
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*\n?", "", raw.strip(), flags=re.MULTILINE)
    cleaned = re.sub(r"\n?```\s*$", "", cleaned.strip(), flags=re.MULTILINE)

    # Try direct parse first
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    # Pull out first {...} or [...] using rfind for the closing bracket
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = cleaned.find(open_ch)
        end = cleaned.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue

    # ── Truncated JSON repair ────────────────────────────────────────────────
    # If the response was cut off (finish_reason=length), try to close
    # open brackets/braces so we can parse a partial result.
    start = cleaned.find("{")
    if start == -1:
        start = cleaned.find("[")
    if start != -1:
        fragment = cleaned[start:]
        repaired = _repair_truncated_json(fragment)
        if repaired is not None:
            logger.warning("Parsed truncated JSON via repair (%d chars)", len(fragment))
            return repaired

    raise ValueError(f"No JSON found in response: {raw[:300]!r}")


def _repair_truncated_json(fragment: str) -> Any:
    """Attempt to close unclosed brackets/braces in truncated JSON."""
    # Remove trailing incomplete key/value (after last comma or opening bracket)
    trimmed = re.sub(r',\s*"[^"]*"?\s*:?\s*"?[^"]*$', "", fragment, flags=re.DOTALL)
    if not trimmed:
        trimmed = fragment

    # Count unclosed brackets and braces
    opens = {"[": 0, "{": 0}
    closes = {"]": "[", "}": "{"}
    for ch in trimmed:
        if ch in opens:
            opens[ch] += 1
        elif ch in closes:
            opens[closes[ch]] = max(0, opens[closes[ch]] - 1)

    # Append closing characters
    suffix = "}" * opens["{"] + "]" * opens["["]
    try:
        return json.loads(trimmed + suffix)
    except json.JSONDecodeError:
        return None


# ─── from_structured ──────────────────────────────────────────────────────────

def from_structured(data: dict[str, Any], source_url: str = "") -> RecipeData:
    """
    Convert a recipe-scrapers result dict to RecipeData.
    Ingredient strings are parsed with the fast model.
    """
    raw_ingredients: list[str] = data.get("ingredients") or []
    parsed_ingredients = _parse_ingredient_strings(raw_ingredients)

    # Steps: prefer instructions_list, fall back to splitting instructions text
    steps_raw: list[str] = data.get("instructions_list") or []
    if not steps_raw and data.get("instructions"):
        steps_raw = _split_instructions(data["instructions"])

    steps = [
        StepData(order=i + 1, instruction=inst, timer_seconds=parse_duration_seconds(inst))
        for i, inst in enumerate(s for s in steps_raw if s)
    ]

    title = tidy_title(data.get("title") or "Untitled Recipe")
    raw_cuisine = data.get("cuisine")
    return RecipeData(
        title=title,
        description=data.get("description"),
        source_url=source_url,
        image_url=data.get("image"),
        cook_time=parse_minutes(data.get("cook_time")),
        prep_time=parse_minutes(data.get("prep_time")),
        servings=_parse_servings(data.get("yields")),
        cuisine=raw_cuisine.strip().title() if isinstance(raw_cuisine, str) and raw_cuisine.strip() else None,
        ingredients=parsed_ingredients,
        steps=steps,
        tags=_clean_tags(data.get("tags"), title),
    )


# ─── from_text ────────────────────────────────────────────────────────────────

_SYSTEM_PROMPT = """\
You are a recipe extraction assistant. Given raw text (a cooking video \
transcript or webpage text), extract a complete structured recipe.

Return ONLY a valid JSON object with this exact schema:
{
  "title": "Recipe Title",
  "description": "One or two sentence description",
  "cook_time": 30,
  "prep_time": 15,
  "servings": 4,
  "ingredients": [
    { "name": "all-purpose flour", "amount": 2.0, "unit": "cups", "section": "For the Crust" },
    { "name": "salt",              "amount": 1.0, "unit": "tsp",  "section": "For the Crust" },
    { "name": "vanilla extract",   "amount": null, "unit": null,  "section": "For the Filling" }
  ],
  "steps": [
    { "order": 1, "instruction": "Preheat oven to 175°C (350°F).", "timer_seconds": null, "video_timestamp_seconds": null, "section": "For the Crust" },
    { "order": 2, "instruction": "Mix flour and salt together.",   "timer_seconds": null, "video_timestamp_seconds": null, "section": "For the Crust" },
    { "order": 3, "instruction": "Bake for 25 minutes.",           "timer_seconds": 1500, "video_timestamp_seconds": null, "section": "For the Filling" }
  ],
  "cuisine": "Italian",
  "difficulty": "easy",
  "calories_per_serving": 420,
  "tags": ["lentils", "spinach", "dinner", "one-pot"]
}

Rules:
- amount must be a number (float) or null — never a string like "to taste"
- timer_seconds: set ONLY when the step mentions an explicit duration \
  (e.g. "bake 25 min" → 1500, "simmer for 10 minutes" → 600), otherwise null
- video_timestamp_seconds: map each step to the EARLIEST timestamp in the \
  transcript where that action begins. When the source text contains timestamps \
  in the format "[Ns] text" (e.g. "[120s] now we'll make the crust"), set this \
  to the integer seconds. Timestamps carry across sections — e.g. if the crust \
  section starts at 120s and the filling at 300s, use those values. \
  Example: "[120s] now we'll make the crust" → video_timestamp_seconds: 120. \
  If no timestamps are present, set to null
- section: when the recipe has multiple parts (e.g. a pie with crust + filling, \
  or a dish with sauce + main), set section to a descriptive label like \
  "For the Crust", "For the Filling", "For the Sauce". If the recipe has \
  only one part, set section to null for all ingredients and steps
- cuisine: the cuisine style (e.g. "Italian", "Mexican", "Japanese", "Indian", "American") or null if unclear
- difficulty: "easy", "medium" or "hard" for a home cook
- calories_per_serving: your best integer estimate of kcal per serving from the \
  ingredients and servings, or null if you can't estimate it
- tags: 3–10 lowercase tags covering: (a) the 2–3 key ingredients \
  (e.g. "lentils", "spinach", "tofu", "chicken", "chickpeas"), \
  (b) meal type (e.g. "dinner", "breakfast", "dessert", "snack", "side-dish"), \
  (c) cooking method if notable (e.g. "one-pot", "baked", "grilled", "no-cook", \
  "air-fryer", "slow-cooker"). Use single words or two-word-hyphenated tags; \
  never the dish name itself, never dietary labels (these are computed separately), \
  never generic words like "recipe", "food", "dish", "cooking"
- Only include ingredients and steps that are actually in the text — never \
  invent them. If the text has no real recipe (e.g. it only says the recipe is \
  on a blog or "link in bio"), return empty "ingredients" and "steps" arrays
- Always output in English regardless of the input language — translate \
  titles, descriptions, ingredient names, and step instructions if needed
- Return ONLY the JSON — no prose, no markdown fences
"""


def from_text(
    text: str,
    source_url: str = "",
    title_hint: str = "",
) -> RecipeData:
    """
    Extract a structured recipe from unstructured text using the smart model.
    Suitable for YouTube transcripts or pages that recipe-scrapers couldn't parse.
    """
    user_content = "Extract the recipe from this text"
    if title_hint:
        user_content += f" (page/video title: '{title_hint}')"
    # Limit input to ~15000 chars — large enough for full transcripts
    user_content += f":\n\n{text[:15000]}"

    raw = chat_complete(
        model=SMART_MODEL,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user",   "content": user_content},
        ],
        temperature=0.1,
        max_tokens=8192,
        json_mode=True,
    )

    try:
        data = _extract_json(raw)
    except ValueError as exc:
        logger.error("Extractor JSON parse failed: %s", exc)
        data = None
    if not isinstance(data, dict):
        raise RecipeIncompleteError("The AI couldn't read a recipe from this page.")

    return _dict_to_recipe_data(data, source_url)


# ─── Ingredient string parser ─────────────────────────────────────────────────

_ING_PARSE_PROMPT = """\
Parse each recipe ingredient string into structured JSON.
Return a JSON array — one element per ingredient in the same order.
Each element: { "name": string, "amount": number|null, "unit": string|null }

Rules:
- Strip preparation notes from name (e.g. "sifted", "finely chopped", "room temperature")
- Keep the core ingredient name in lowercase (e.g. "all-purpose flour", "unsalted butter")
- amount must be a number or null — convert fractions (½ → 0.5, ¼ → 0.25)
- unit should be abbreviated standard form or null (cups, tbsp, tsp, g, kg, oz, lb, ml, l)
- Return ONLY the JSON array — no prose
"""


def _parse_ingredient_strings(ingredient_strings: list[str]) -> list[IngredientData]:
    """
    Use the fast model to parse strings like "2¼ cups all-purpose flour, sifted"
    into structured IngredientData. All ingredients are sent in one API call.
    """
    if not ingredient_strings:
        return []

    lines = "\n".join(f"- {s}" for s in ingredient_strings)
    prompt = f"{_ING_PARSE_PROMPT}\n\nIngredients:\n{lines}"

    try:
        raw = chat_complete(
            model=FAST_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=2048,
        )
        parsed: list[dict] = _extract_json(raw)
    except Exception as exc:
        logger.warning("Ingredient parse failed (%s) — using raw strings", exc)
        return [IngredientData(name=s.strip()) for s in ingredient_strings]

    results: list[IngredientData] = []
    for item, raw_str in zip(parsed, ingredient_strings):
        if not isinstance(item, dict):
            results.append(IngredientData(name=raw_str.strip()))
            continue
        name = (item.get("name") or raw_str).strip()
        results.append(
            IngredientData(
                name=name,
                amount=parse_amount(item.get("amount")),
                unit=canonical_unit(item.get("unit")),
            )
        )

    # Pad if the AI returned fewer items than expected
    for raw_str in ingredient_strings[len(results):]:
        results.append(IngredientData(name=raw_str.strip()))

    return results


# ─── Dict → RecipeData conversion ────────────────────────────────────────────

def _dict_to_recipe_data(data: dict[str, Any], source_url: str) -> RecipeData:
    """Convert an AI-extracted dict (from from_text) to a RecipeData object."""
    ingredients: list[IngredientData] = []
    for item in data.get("ingredients") or []:
        if not isinstance(item, dict):
            continue
        name = (item.get("name") or "").strip()
        if not name:
            continue
        section_raw = item.get("section")
        ingredients.append(
            IngredientData(
                name=name,
                amount=parse_amount(item.get("amount")),
                unit=canonical_unit(item.get("unit")) if isinstance(item.get("unit"), str) else None,
                section=str(section_raw).strip()[:255] if section_raw else None,
            )
        )

    steps: list[StepData] = []
    for item in data.get("steps") or []:
        if not isinstance(item, dict):
            continue
        instruction = (item.get("instruction") or "").strip()
        if not instruction:
            continue
        timer = parse_amount(item.get("timer_seconds"))
        vts = parse_amount(item.get("video_timestamp_seconds"))
        section_raw = item.get("section")
        steps.append(
            StepData(
                order=len(steps) + 1,
                instruction=instruction,
                timer_seconds=int(timer) if timer else parse_duration_seconds(instruction),
                video_timestamp_seconds=int(vts) if vts else None,
                section=str(section_raw).strip()[:255] if section_raw else None,
            )
        )

    title = tidy_title(str(data.get("title") or "Imported Recipe"))
    raw_cuisine = data.get("cuisine")
    return RecipeData(
        title=title,
        description=data.get("description") if isinstance(data.get("description"), str) else None,
        source_url=source_url,
        image_url=data.get("image_url") if isinstance(data.get("image_url"), str) else None,
        cook_time=parse_minutes(data.get("cook_time")),
        prep_time=parse_minutes(data.get("prep_time")),
        servings=_parse_servings(data.get("servings")),
        cuisine=raw_cuisine.strip().title()[:100] if isinstance(raw_cuisine, str) and raw_cuisine.strip() else None,
        difficulty=_difficulty(data.get("difficulty")),
        calories_per_serving=_calories(data.get("calories_per_serving")),
        ingredients=ingredients,
        steps=steps,
        tags=_clean_tags(data.get("tags"), title),
    )


# ─── Dietary tag classifier ────────────────────────────────────────────────────

def apply_dietary_tags(recipe_data: "RecipeData", norm_map: dict) -> None:
    """
    Replace any model-generated diet labels with deterministic ones computed
    from the normalised ingredients (rules in app.services.ingredients.diet_tags).

    Must be called AFTER normalisation so norm_map is populated.
    Modifies recipe_data.tags in-place.
    """
    from app.services.ingredients import DIET_TAGS, diet_tags  # noqa: PLC0415

    items = []
    for ing in recipe_data.ingredients:
        norm = norm_map.get(ing.name)
        items.append((ing.name, norm.normalized_name if norm else None, norm.category if norm else None))

    tags = {t for t in recipe_data.tags if t not in DIET_TAGS}
    if items:
        tags |= diet_tags(items)
    recipe_data.tags = sorted(tags)
