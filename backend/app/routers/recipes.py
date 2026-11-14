"""
/recipes  — CRUD + paginated search with tag filtering.

Permissions:
  GET  — any authenticated user
  POST — any authenticated user (becomes owner)
  PUT  — owner or admin
  DELETE — owner or admin
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import get_current_user
from app.database import get_db
from app.models import Ingredient, PantryItem, Recipe, Step, Tag, User, UserRole
from app.schemas import (
    CookableRecipe,
    PaginatedRecipes,
    RecipeCreate,
    RecipeOut,
    RecipeSummary,
    RecipeUpdate,
    TagOut,
)

router = APIRouter()


# ─── Helpers ──────────────────────────────────────────────────────────────────

async def _get_recipe_or_404(recipe_id: int, db: AsyncSession) -> Recipe:
    result = await db.execute(
        select(Recipe)
        .where(Recipe.id == recipe_id)
        .options(
            selectinload(Recipe.ingredients),
            selectinload(Recipe.steps),
            selectinload(Recipe.tags),
        )
    )
    recipe = result.scalar_one_or_none()
    if not recipe:
        raise HTTPException(status_code=404, detail="Recipe not found")
    return recipe


async def _prepare_ingredients(items: list, previous: dict) -> list[dict]:
    """
    Ingredient rows ready to insert. Keeps the stored normalized_name/parent/category
    for names that didn't change; normalizes new or renamed ingredients via
    the dictionary / normalizer agent.
    """
    from starlette.concurrency import run_in_threadpool  # noqa: PLC0415

    from app.agents.normalizer_agent import normalize_ingredients  # noqa: PLC0415
    from app.utils.text import canonical_unit  # noqa: PLC0415

    rows = []
    for item in items:
        row = item.model_dump()
        row["unit"] = canonical_unit(row.get("unit"))
        # Only trust stored values for names that didn't change
        kept = previous.get(row["name"].strip().lower())
        row["normalized_name"], row["parent_name"], row["category"] = kept if kept else (None, None, None)
        rows.append(row)

    todo = [r["name"] for r in rows if not (r.get("normalized_name") and r.get("category"))]
    if todo:
        results = await run_in_threadpool(normalize_ingredients, todo)
        by_name = {r.original_name: r for r in results}
        for row in rows:
            norm = by_name.get(row["name"])
            if norm and not (row.get("normalized_name") and row.get("category")):
                row["normalized_name"], row["parent_name"], row["category"] = norm.normalized_name, norm.parent, norm.category
    return rows


def _assert_can_modify(recipe: Recipe, user: User) -> None:
    if recipe.owner_id != user.id and user.role != UserRole.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to modify this recipe",
        )


async def _resolve_tags(tag_names: List[str], db: AsyncSession) -> List[Tag]:
    tags: List[Tag] = []
    for raw_name in tag_names:
        name = raw_name.strip().lower()
        if not name:
            continue
        result = await db.execute(select(Tag).where(Tag.name == name))
        tag = result.scalar_one_or_none()
        if not tag:
            tag = Tag(name=name)
            db.add(tag)
            await db.flush()
        tags.append(tag)
    return tags


# ─── GET /recipes ─────────────────────────────────────────────────────────────

@router.get("", response_model=PaginatedRecipes)
async def list_recipes(
    page: int = Query(1, ge=1, description="1-based page number"),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None, description="Full-text search on title and description"),
    tags: Optional[List[str]] = Query(None, description="Filter by tag names (AND logic)"),
    cuisine: Optional[str] = Query(None, description="Filter by cuisine (exact match, case-insensitive)"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return a paginated list of recipes, optionally filtered by search text and tags."""
    # ── build base query ──
    base = select(Recipe).options(selectinload(Recipe.tags))
    base = base.where(Recipe.owner_id == current_user.id)

    if search:
        term = f"%{search.strip()}%"
        base = base.where(
            or_(
                Recipe.title.ilike(term),
                Recipe.description.ilike(term),
            )
        )

    if cuisine:
        base = base.where(func.lower(Recipe.cuisine) == cuisine.strip().lower())

    if tags:
        # Each tag must match (successive inner joins act as AND)
        for tag_name in tags:
            tag_alias = Tag.__table__.alias()
            base = (
                base
                .join(Recipe.tags)
                .where(Tag.name == tag_name.strip().lower())
                .distinct()
            )

    # ── count ──
    count_q = select(func.count()).select_from(base.subquery())
    total: int = await db.scalar(count_q) or 0

    # ── fetch page ──
    paged = (
        base
        .order_by(Recipe.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(paged)
    recipes = result.scalars().unique().all()

    return PaginatedRecipes(total=total, page=page, page_size=page_size, items=list(recipes))


# ─── GET /recipes/cuisines ────────────────────────────────────────────────────

@router.get("/cuisines")
async def list_cuisines(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return distinct cuisine values with counts from user's recipes."""
    result = await db.execute(
        select(Recipe.cuisine, func.count(Recipe.id).label("count"))
        .where(Recipe.owner_id == current_user.id, Recipe.cuisine.isnot(None), Recipe.cuisine != "")
        .group_by(Recipe.cuisine)
        .order_by(func.count(Recipe.id).desc())
    )
    return [{"cuisine": row[0], "count": row[1]} for row in result.all()]


# ─── GET /recipes/tags ────────────────────────────────────────────────────────

@router.get("/tags", response_model=List[TagOut])
async def list_tags(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Tags used on the current user's recipes (for the filter UI)."""
    result = await db.execute(
        select(Tag)
        .join(Tag.recipes)
        .where(Recipe.owner_id == current_user.id)
        .distinct()
        .order_by(Tag.name)
    )
    return result.scalars().all()


# ─── GET /recipes/cookable ────────────────────────────────────────────────────

@router.get("/cookable", response_model=List[CookableRecipe])
async def cookable_recipes(
    limit: int = Query(30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Return recipes the user can cook based on their pantry contents.

    Names on both sides are resolved to the canonical ingredient ("Onions" and
    "red onion" both mean "onion"). Basics (salt, oil, water…) are assumed to
    be in the kitchen, so they neither count for nor against a recipe. Pantry
    rows that are expired or used up (quantity 0) are ignored. Ranked by match,
    then fewest missing, then how many soon-to-expire items the recipe uses.
    """
    from datetime import date, timedelta  # noqa: PLC0415
    from app.services.ingredients import resolve  # noqa: PLC0415

    def canon(name: Optional[str]) -> Optional[str]:
        if not name or not name.strip():
            return None
        info = resolve(name.strip().lower())
        return info.name if info else name.strip().lower()

    today = date.today()
    soon = today + timedelta(days=3)
    pantry_result = await db.execute(
        select(PantryItem).where(PantryItem.owner_id == current_user.id)
    )
    pantry: dict[str, bool] = {}        # canonical name → expiring soon?
    for row in pantry_result.scalars().all():
        if (row.quantity is not None and row.quantity <= 0) or (
            row.expires_on and row.expires_on < today
        ):
            continue
        name = canon(row.normalized_name)
        if name:
            pantry[name] = pantry.get(name, False) or bool(row.expires_on and row.expires_on <= soon)

    if not pantry:
        return []

    recipes_result = await db.execute(
        select(Recipe).options(
            selectinload(Recipe.ingredients),
            selectinload(Recipe.tags),
        ).where(Recipe.owner_id == current_user.id)
    )
    all_recipes = recipes_result.scalars().unique().all()

    cookable = []
    for recipe in all_recipes:
        matched = 0
        urgent = 0
        missing: list[str] = []
        for ing in recipe.ingredients:
            if ing.category == "basics":
                continue
            # Pantry "cheese" covers a recipe asking for cheddar
            hit = next(
                (n for n in (canon(ing.normalized_name or ing.name), canon(ing.parent_name)) if n and n in pantry),
                None,
            )
            if hit:
                matched += 1
                urgent += pantry[hit]
            else:
                missing.append(ing.normalized_name or ing.name)
        total = matched + len(missing)
        if matched == 0 or total < 2:
            continue
        cookable.append((recipe, matched / total, matched, total, missing, urgent))

    # Best match first; ties go to fewer missing, then more expiring items used up
    cookable.sort(key=lambda x: (-x[1], len(x[4]), -x[5]))

    results = []
    for recipe, match_pct, matched, total, missing, _urgent in cookable[:limit]:
        results.append(CookableRecipe(
            id=recipe.id,
            title=recipe.title,
            description=recipe.description,
            source_url=recipe.source_url,
            image_url=recipe.image_url,
            prep_time_minutes=recipe.prep_time_minutes,
            cook_time_minutes=recipe.cook_time_minutes,
            servings=recipe.servings,
            calories_per_serving=recipe.calories_per_serving,
            cuisine=recipe.cuisine,
            difficulty=recipe.difficulty,
            created_at=recipe.created_at,
            tags=[{"id": t.id, "name": t.name} for t in recipe.tags],
            match_percentage=match_pct,
            matched_ingredients=matched,
            total_ingredients=total,
            missing_ingredients=missing,
        ))
    return results


# ─── GET /recipes/{id} ────────────────────────────────────────────────────────

@router.get("/{recipe_id}", response_model=RecipeOut)
async def get_recipe(
    recipe_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    recipe = await _get_recipe_or_404(recipe_id, db)
    if recipe.owner_id != current_user.id and current_user.role != UserRole.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to view this recipe",
        )
    return recipe


# ─── POST /recipes ────────────────────────────────────────────────────────────

@router.post("", response_model=RecipeOut, status_code=status.HTTP_201_CREATED)
async def create_recipe(
    data: RecipeCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    recipe = Recipe(
        title=data.title,
        description=data.description,
        source_url=data.source_url,
        image_url=data.image_url,
        cook_time_minutes=data.cook_time_minutes,
        prep_time_minutes=data.prep_time_minutes,
        servings=data.servings,
        calories_per_serving=data.calories_per_serving,
        cuisine=data.cuisine,
        difficulty=data.difficulty,
        owner_id=current_user.id,
    )
    db.add(recipe)
    await db.flush()  # get recipe.id before adding children

    for ing in await _prepare_ingredients(data.ingredients, previous={}):
        db.add(Ingredient(recipe_id=recipe.id, **ing))

    for step in data.steps:
        db.add(Step(recipe_id=recipe.id, **step.model_dump()))

    recipe.tags = await _resolve_tags(data.tags, db)

    await db.flush()
    return await _get_recipe_or_404(recipe.id, db)


# ─── PUT /recipes/{id} ────────────────────────────────────────────────────────

@router.put("/{recipe_id}", response_model=RecipeOut)
async def update_recipe(
    recipe_id: int,
    data: RecipeUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    recipe = await _get_recipe_or_404(recipe_id, db)
    _assert_can_modify(recipe, current_user)

    # Update scalar fields that were sent (partial update); an explicit null
    # clears the field, except title which is required.
    scalar_fields = ["title", "description", "source_url", "secondary_source_url",
                     "image_url", "cook_time_minutes", "prep_time_minutes", "servings",
                     "calories_per_serving", "cuisine", "difficulty"]
    for field in scalar_fields:
        if field not in data.model_fields_set:
            continue
        value = getattr(data, field)
        if value is None and field == "title":
            continue
        setattr(recipe, field, value)

    # Replace ingredient list, keeping normalization for unchanged names
    if data.ingredients is not None:
        previous = {
            ing.name.strip().lower(): (ing.normalized_name, ing.parent_name, ing.category)
            for ing in recipe.ingredients
        }
        for ing in list(recipe.ingredients):
            await db.delete(ing)
        await db.flush()
        for ing in await _prepare_ingredients(data.ingredients, previous):
            db.add(Ingredient(recipe_id=recipe.id, **ing))

    # Replace step list
    if data.steps is not None:
        for step in list(recipe.steps):
            await db.delete(step)
        await db.flush()
        for step in data.steps:
            db.add(Step(recipe_id=recipe.id, **step.model_dump()))

    # Replace tag list
    if data.tags is not None:
        recipe.tags = await _resolve_tags(data.tags, db)

    await db.flush()
    return await _get_recipe_or_404(recipe_id, db)


# ─── DELETE /recipes/{id} ─────────────────────────────────────────────────────

@router.delete("/{recipe_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_recipe(
    recipe_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Recipe).where(Recipe.id == recipe_id))
    recipe = result.scalar_one_or_none()
    if not recipe:
        raise HTTPException(status_code=404, detail="Recipe not found")
    _assert_can_modify(recipe, current_user)
    image_url = recipe.image_url
    await db.execute(delete(Recipe).where(Recipe.id == recipe_id))

    from app.services.media import delete_image  # noqa: PLC0415
    delete_image(image_url)
