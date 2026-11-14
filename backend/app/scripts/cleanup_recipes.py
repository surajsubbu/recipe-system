"""
One-off clean-up of existing recipe data (see the Round 1 plan).

    docker compose exec backend python -m app.scripts.cleanup_recipes --dry-run
    docker compose exec backend python -m app.scripts.cleanup_recipes
    docker compose exec backend python -m app.scripts.cleanup_recipes --steps images

Every step is idempotent and prints what it changes. --dry-run rolls back at
the end (images are downloaded to a temp name and deleted again).
"""
import argparse
import logging


from app.database import SyncSessionLocal
from app.models import Collection, Recipe

logging.basicConfig(level=logging.WARNING)

STEPS: dict = {}


def step(name):
    def deco(fn):
        STEPS[name] = fn
        return fn
    return deco


def _say(msg: str) -> None:
    print(msg, flush=True)


# ─── Step: images ─────────────────────────────────────────────────────────────

@step("images")
def fix_images(db, dry_run: bool) -> None:
    """Download every external recipe/collection image to local /media storage."""
    from app.services.media import delete_image, is_local_media, save_image  # noqa: PLC0415

    for recipe in db.query(Recipe).order_by(Recipe.id):
        if not recipe.image_url or is_local_media(recipe.image_url):
            continue
        local = save_image(recipe.image_url)
        if not local:
            _say(f"  ! recipe {recipe.id} '{recipe.title}': image could not be downloaded — kept link")
            continue
        _say(f"  recipe {recipe.id}: image saved → {local}")
        if dry_run:
            delete_image(local)
        else:
            recipe.image_url = local

    for col in db.query(Collection):
        if col.cover_image_url and not is_local_media(col.cover_image_url):
            local = save_image(col.cover_image_url)
            if local and not dry_run:
                col.cover_image_url = local
            elif local:
                delete_image(local)


# ─── Step: source URLs ────────────────────────────────────────────────────────

@step("urls")
def fix_source_urls(db, dry_run: bool) -> None:
    """Drop tracking params (utm_*, igsh, stkn…) so re-imports are detected as duplicates."""
    from app.utils.text import clean_source_url  # noqa: PLC0415

    for recipe in db.query(Recipe).order_by(Recipe.id):
        for attr in ("source_url", "secondary_source_url"):
            old = getattr(recipe, attr)
            if old:
                new = clean_source_url(old)
                if new != old:
                    _say(f"  recipe {recipe.id} {attr}: {old[:70]} → {new}")
                    setattr(recipe, attr, new)


# ─── Step: ingredients ────────────────────────────────────────────────────────

@step("ingredients")
def fix_ingredients(db, dry_run: bool) -> None:
    """Re-normalize every ingredient through the dictionary (LLM only for unknowns); families; canonical units."""
    from app.agents.normalizer_agent import normalize_ingredients  # noqa: PLC0415
    from app.models import Ingredient  # noqa: PLC0415
    from app.utils.text import canonical_unit  # noqa: PLC0415

    rows = db.query(Ingredient).order_by(Ingredient.recipe_id, Ingredient.id).all()
    names = sorted({r.name for r in rows})
    by_name = {r.original_name: r for r in normalize_ingredients(names)}
    changed = 0
    for row in rows:
        norm = by_name[row.name]
        unit = canonical_unit(row.unit)
        old = (row.normalized_name, row.parent_name, row.category, row.unit)
        new = (norm.normalized_name, norm.parent, norm.category, unit)
        if old != new:
            changed += 1
            _say(f"  r{row.recipe_id} {row.name!r}: {'/'.join(v or '∅' for v in old)} → {'/'.join(v or '∅' for v in new)}")
            row.normalized_name, row.parent_name, row.category, row.unit = new
    _say(f"  {changed} of {len(rows)} ingredient rows changed")


# ─── Step: shopping ───────────────────────────────────────────────────────────

@step("shopping")
def fix_shopping_items(db, dry_run: bool) -> None:
    """
    Undo the old collapsing on existing shopping-list items ("cheese" → feta,
    family cheese) and record each source recipe's own ingredient wording.
    Reads the recipe ingredients, so run it after the "ingredients" step.
    """
    from app.models import ShoppingItem  # noqa: PLC0415
    from app.services.ingredients import resolve  # noqa: PLC0415

    changed = 0
    for item in db.query(ShoppingItem).order_by(ShoppingItem.id).all():
        old = (item.name, item.parent_name, [s.ingredient_name for s in item.sources])
        name = item.name.lower()
        specifics = set()
        for src in item.sources:
            # The recipe line(s) this item was made from: same name, or a variant of it
            matches = [
                ing for ing in src.recipe.ingredients
                if name in ((ing.normalized_name or "").lower(), (ing.parent_name or "").lower())
                and (ing.unit or "").lower() == (src.unit or "").lower()
            ]
            if len(matches) == 1:
                src.ingredient_name = matches[0].name[:500]
            specifics |= {(m.normalized_name, m.parent_name) for m in matches}
        if len(specifics) == 1:
            item.name, item.parent_name = next(iter(specifics))
        else:
            # Typed in by hand, or merged from different variants: keep the name
            info = resolve(item.name)
            item.parent_name = info.parent if info else None
        new = (item.name, item.parent_name, [s.ingredient_name for s in item.sources])
        if new != old:
            changed += 1
            _say(f"  item {item.id}: {old[0]!r} (family {old[1] or '∅'}) → {new[0]!r} (family {new[1] or '∅'}); "
                 f"recipe wording {old[2]} → {new[2]}")
    _say(f"  {changed} shopping item(s) changed")


# ─── Step: tags ───────────────────────────────────────────────────────────────

@step("tags")
def fix_tags(db, dry_run: bool) -> None:
    """Canonical tag names, merge duplicates, drop dish-name tags, delete unused tags."""
    from app.models import Tag  # noqa: PLC0415
    from app.utils.text import canonical_tag  # noqa: PLC0415

    tag_cache = {t.name: t for t in db.query(Tag)}

    def get_tag(name: str) -> Tag:
        if name not in tag_cache:
            tag_cache[name] = Tag(name=name)
            db.add(tag_cache[name])
        return tag_cache[name]

    for recipe in db.query(Recipe).order_by(Recipe.id):
        old = sorted(t.name for t in recipe.tags)
        new = sorted({c for c in (canonical_tag(n, recipe.title) for n in old) if c})
        if old != new:
            _say(f"  recipe {recipe.id}: {old} → {new}")
            recipe.tags = [get_tag(n) for n in new]
    db.flush()
    unused = [t for t in db.query(Tag) if not t.recipes]
    for t in unused:
        db.delete(t)
    _say(f"  deleted {len(unused)} unused tags; {len(tag_cache) - len(unused)} remain")


# ─── Step: diet tags ──────────────────────────────────────────────────────────

@step("diet")
def fix_diet_tags(db, dry_run: bool) -> None:
    """Recompute vegan / vegetarian / eggetarian from ingredients (eggs are not vegetarian)."""
    from app.models import Tag  # noqa: PLC0415
    from app.services.ingredients import DIET_TAGS, diet_tags  # noqa: PLC0415

    tags_by_name = {t.name: t for t in db.query(Tag)}
    for recipe in db.query(Recipe).order_by(Recipe.id):
        wanted = diet_tags([(i.name, i.normalized_name, i.category) for i in recipe.ingredients])
        current = {t.name for t in recipe.tags if t.name in DIET_TAGS}
        if current == wanted:
            continue
        _say(f"  recipe {recipe.id} '{recipe.title}': {sorted(current) or '–'} → {sorted(wanted) or '–'}")
        keep = [t for t in recipe.tags if t.name not in DIET_TAGS]
        for name in sorted(wanted):
            if name not in tags_by_name:
                tags_by_name[name] = Tag(name=name)
                db.add(tags_by_name[name])
            keep.append(tags_by_name[name])
        recipe.tags = keep
    db.flush()
    for t in db.query(Tag):
        if not t.recipes:
            db.delete(t)


# ─── Step: timers ─────────────────────────────────────────────────────────────

@step("timers")
def fix_timers(db, dry_run: bool) -> None:
    """Add timer_seconds to steps that mention a duration but have none."""
    from app.models import Step  # noqa: PLC0415
    from app.utils.text import parse_duration_seconds  # noqa: PLC0415

    for st in db.query(Step).filter(Step.timer_seconds.is_(None)).order_by(Step.recipe_id, Step.order):
        secs = parse_duration_seconds(st.instruction)
        if secs:
            _say(f"  r{st.recipe_id} step {st.order}: timer {secs // 60}m{secs % 60:02d}s — {st.instruction[:70]}")
            st.timer_seconds = secs


# ─── Step: titles ─────────────────────────────────────────────────────────────

@step("titles")
def fix_titles(db, dry_run: bool) -> None:
    """Title-case titles that are ALL CAPS or all lower case."""
    from app.utils.text import tidy_title  # noqa: PLC0415

    for recipe in db.query(Recipe).order_by(Recipe.id):
        new = tidy_title(recipe.title)
        if new != recipe.title:
            _say(f"  recipe {recipe.id}: {recipe.title!r} → {new!r}")
            recipe.title = new


# ─── Step: details (cuisine, difficulty, calories) ────────────────────────────

_DETAILS_PROMPT = """\
For this recipe, return ONLY a JSON object:
{{"cuisine": "<e.g. Indian, Italian, German, American — or null>",
  "difficulty": "easy" | "medium" | "hard",
  "calories_per_serving": <integer kcal estimate per serving, or null>}}

Title: {title}
Servings: {servings}
Ingredients:
{ingredients}
Steps:
{steps}
"""


@step("details")
def fill_details(db, dry_run: bool) -> None:
    """Fill missing cuisine / difficulty / calories with one SMART-model call per recipe."""
    from app.agents.extractor_agent import _calories, _difficulty, _extract_json  # noqa: PLC0415
    from app.agents.openrouter import SMART_MODEL, chat_complete  # noqa: PLC0415

    for recipe in db.query(Recipe).order_by(Recipe.id):
        if recipe.cuisine and recipe.difficulty and recipe.calories_per_serving:
            continue
        prompt = _DETAILS_PROMPT.format(
            title=recipe.title,
            servings=recipe.servings or "unknown",
            ingredients="\n".join(
                f"- {i.amount or ''} {i.unit or ''} {i.name}".replace("  ", " ") for i in recipe.ingredients
            ),
            steps="\n".join(f"{s.order}. {s.instruction}" for s in sorted(recipe.steps, key=lambda s: s.order))[:4000],
        )
        try:
            data = _extract_json(chat_complete(
                model=SMART_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.0,
                max_tokens=300,
                json_mode=True,
            ))
        except Exception as exc:  # noqa: BLE001
            _say(f"  ! recipe {recipe.id}: details lookup failed ({exc})")
            continue
        if not isinstance(data, dict):
            continue
        changes = []
        cuisine = data.get("cuisine")
        if not recipe.cuisine and isinstance(cuisine, str) and cuisine.strip() and cuisine.lower() != "null":
            recipe.cuisine = cuisine.strip().title()[:100]
            changes.append(f"cuisine={recipe.cuisine}")
        if not recipe.difficulty and _difficulty(data.get("difficulty")):
            recipe.difficulty = _difficulty(data.get("difficulty"))
            changes.append(f"difficulty={recipe.difficulty}")
        if not recipe.calories_per_serving and _calories(data.get("calories_per_serving")):
            recipe.calories_per_serving = _calories(data.get("calories_per_serving"))
            changes.append(f"≈{recipe.calories_per_serving} kcal")
        if changes:
            _say(f"  recipe {recipe.id} '{recipe.title}': {', '.join(changes)}")


# ─── Step: re-import thin recipes ─────────────────────────────────────────────

@step("reimport")
def reimport_thin(db, dry_run: bool) -> None:
    """
    Re-run the import pipeline for recipes with ≤2 ingredients or ≤1 step.
    The new version replaces the old content (same recipe id) only if it has
    more ingredients and steps; the temporary copy is always removed.
    """
    from app.tasks.ingest import ingest_url_task  # noqa: PLC0415

    thin = [
        r for r in db.query(Recipe).order_by(Recipe.id)
        if r.source_url and (len(r.ingredients) <= 2 or len(r.steps) <= 1)
    ]
    for old in thin:
        _say(f"  recipe {old.id} '{old.title}' ({len(old.ingredients)} ingredients, {len(old.steps)} steps) — re-importing…")
        result = ingest_url_task.apply(args=[old.source_url, old.owner_id], kwargs={"force": True})
        if not result.successful():
            _say(f"    ✗ import failed: {result.result}")
            _say("    → leave for manual edit")
            continue
        # The pipeline committed a temporary copy in its own session — read it
        # (and always delete it) through a separate session.
        tmp = SyncSessionLocal()
        try:
            new = tmp.get(Recipe, result.result["recipe_id"])
            better = len(new.ingredients) > len(old.ingredients) and len(new.steps) > len(old.steps)
            _say(f"    new version: {len(new.ingredients)} ingredients, {len(new.steps)} steps — "
                 f"{'better, replacing' if better else 'not better, keeping the old one'}")
            if better and not dry_run:
                _copy_recipe_content(db, new, old)
            from app.services.media import delete_image  # noqa: PLC0415
            if new.image_url != old.image_url:
                delete_image(new.image_url)
            tmp.delete(new)
            tmp.commit()
        finally:
            tmp.close()


def _copy_recipe_content(db, src: Recipe, dst: Recipe) -> None:
    from app.models import Ingredient, Step, Tag  # noqa: PLC0415

    for child in list(dst.ingredients) + list(dst.steps):
        db.delete(child)
    db.flush()
    for ing in src.ingredients:
        db.add(Ingredient(recipe_id=dst.id, name=ing.name, amount=ing.amount, unit=ing.unit,
                          normalized_name=ing.normalized_name, parent_name=ing.parent_name,
                          category=ing.category, section=ing.section))
    for st in src.steps:
        db.add(Step(recipe_id=dst.id, order=st.order, instruction=st.instruction,
                    timer_seconds=st.timer_seconds, video_timestamp_seconds=st.video_timestamp_seconds,
                    section=st.section))
    for attr in ("title", "description", "prep_time_minutes", "cook_time_minutes", "servings",
                 "cuisine", "difficulty", "calories_per_serving", "transcript", "secondary_source_url"):
        if getattr(src, attr):
            setattr(dst, attr, getattr(src, attr))
    names = [t.name for t in src.tags]
    existing = {t.name: t for t in db.query(Tag).filter(Tag.name.in_(names))}
    dst.tags = [existing.get(n) or Tag(name=n) for n in names]
    db.expire(dst, ["ingredients", "steps"])


# ─── Runner ───────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="show changes, then roll back")
    parser.add_argument("--steps", default=",".join(STEPS), help=f"comma list, default all: {','.join(STEPS)}")
    args = parser.parse_args()

    wanted = [s.strip() for s in args.steps.split(",") if s.strip()]
    unknown = [s for s in wanted if s not in STEPS]
    if unknown:
        parser.error(f"unknown steps: {unknown}")

    db = SyncSessionLocal()
    try:
        for name in STEPS:           # always run in declared order
            if name in wanted:
                _say(f"── {name} ──")
                STEPS[name](db, args.dry_run)
                db.flush()
        if args.dry_run:
            db.rollback()
            _say("DRY RUN — nothing saved.")
        else:
            db.commit()
            _say("Saved.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
