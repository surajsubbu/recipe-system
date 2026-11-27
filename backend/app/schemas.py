"""
Pydantic v2 schemas — request bodies, response models, and paginated wrappers.
All ORM models are mapped with model_config = {"from_attributes": True}.
"""
from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel, Field, computed_field, field_validator

from app.models import MealType, UserRole


# ─── Tags ─────────────────────────────────────────────────────────────────────

class TagOut(BaseModel):
    id: int
    name: str

    model_config = {"from_attributes": True}


# ─── Ingredients ──────────────────────────────────────────────────────────────

class IngredientBase(BaseModel):
    name: str
    amount: Optional[float] = None
    unit: Optional[str] = None
    section: Optional[str] = None


class IngredientCreate(IngredientBase):
    # Sent back unchanged by the edit form so categories survive a save;
    # filled in by the server for new or renamed ingredients.
    normalized_name: Optional[str] = None
    parent_name: Optional[str] = None
    category: Optional[str] = None


class IngredientOut(IngredientBase):
    id: int
    normalized_name: Optional[str] = None
    parent_name: Optional[str] = None
    category: Optional[str] = None

    model_config = {"from_attributes": True}

    @computed_field
    @property
    def icon(self) -> str:
        """Emoji for the ingredient row — from the ingredient dictionary, else its category."""
        from app.services.ingredients import icon_for  # noqa: PLC0415
        return icon_for(self.normalized_name, self.category, self.parent_name)


# ─── Steps ────────────────────────────────────────────────────────────────────

class StepBase(BaseModel):
    order: int
    instruction: str
    timer_seconds: Optional[int] = None
    video_timestamp_seconds: Optional[int] = None
    section: Optional[str] = None


class StepCreate(StepBase):
    pass


class StepOut(StepBase):
    id: int

    model_config = {"from_attributes": True}


# ─── Recipes ──────────────────────────────────────────────────────────────────

class RecipeBase(BaseModel):
    title: str
    description: Optional[str] = None
    source_url: Optional[str] = None
    secondary_source_url: Optional[str] = None
    image_url: Optional[str] = None
    cook_time_minutes: Optional[int] = None
    prep_time_minutes: Optional[int] = None
    servings: Optional[int] = None
    calories_per_serving: Optional[int] = None
    cuisine: Optional[str] = None
    difficulty: Optional[str] = None


class RecipeCreate(RecipeBase):
    ingredients: List[IngredientCreate] = []
    steps: List[StepCreate] = []
    tags: List[str] = []


class RecipeUpdate(BaseModel):
    """All fields optional — only supplied fields are changed."""
    title: Optional[str] = None
    description: Optional[str] = None
    source_url: Optional[str] = None
    secondary_source_url: Optional[str] = None
    image_url: Optional[str] = None
    cook_time_minutes: Optional[int] = None
    prep_time_minutes: Optional[int] = None
    servings: Optional[int] = None
    calories_per_serving: Optional[int] = None
    cuisine: Optional[str] = None
    difficulty: Optional[str] = None
    ingredients: Optional[List[IngredientCreate]] = None
    steps: Optional[List[StepCreate]] = None
    tags: Optional[List[str]] = None


class RecipeSummary(RecipeBase):
    """Lightweight representation used in list / search results."""
    id: int
    created_at: datetime
    tags: List[TagOut] = []

    model_config = {"from_attributes": True}


class RecipeOut(RecipeBase):
    """Full detail view with all nested children."""
    id: int
    created_at: datetime
    updated_at: Optional[datetime] = None
    transcript: Optional[str] = None
    ingredients: List[IngredientOut] = []
    steps: List[StepOut] = []
    tags: List[TagOut] = []

    model_config = {"from_attributes": True}


class PaginatedRecipes(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[RecipeSummary]

    @computed_field
    @property
    def pages(self) -> int:
        """Total page count — the frontend uses it to show pagination controls."""
        return max(1, -(-self.total // self.page_size))


# ─── Ingest jobs ──────────────────────────────────────────────────────────────

class IngestRequest(BaseModel):
    url: str

    @field_validator("url")
    @classmethod
    def url_must_be_safe(cls, v: str) -> str:
        from app.utils.net import UnsafeURLError, assert_public_url  # noqa: PLC0415
        from app.utils.text import clean_source_url  # noqa: PLC0415

        v = v.strip()
        if not v:
            raise ValueError("URL must not be empty")
        if len(v) > 2048:
            raise ValueError("URL must be 2048 characters or fewer")

        # Prepend scheme if missing, then drop tracking params (utm_*, igsh…)
        v = clean_source_url(v if "://" in v else f"https://{v}")
        try:
            assert_public_url(v)
        except UnsafeURLError as exc:
            raise ValueError(str(exc)) from exc
        return v


class IngestJobOut(BaseModel):
    job_id: str
    status: str           # pending | running | done | failed
    progress: Optional[str] = None  # human-readable step label
    recipe_id: Optional[int] = None
    error: Optional[str] = None


# ─── Shopping list ────────────────────────────────────────────────────────────

class ShoppingItemCreate(BaseModel):
    name: str
    amount: Optional[float] = None
    unit: Optional[str] = None
    category: Optional[str] = None


class ShoppingItemUpdate(BaseModel):
    checked: Optional[bool] = None
    name: Optional[str] = None
    amount: Optional[float] = None
    unit: Optional[str] = None
    category: Optional[str] = None


class ShoppingItemSourceOut(BaseModel):
    """One recipe that asked for this item, and how much of it."""
    recipe_id: int
    recipe_title: Optional[str] = None
    amount: Optional[float] = None
    unit: Optional[str] = None
    ingredient_name: Optional[str] = None

    model_config = {"from_attributes": True}


class ShoppingItemOut(BaseModel):
    id: int
    name: str
    parent_name: Optional[str] = None
    amount: Optional[float] = None
    unit: Optional[str] = None
    checked: bool
    category: Optional[str] = None
    product_name: Optional[str] = None
    in_pantry: bool = False
    sources: List[ShoppingItemSourceOut] = []

    model_config = {"from_attributes": True}

    @computed_field
    @property
    def icon(self) -> str:
        from app.services.ingredients import icon_for  # noqa: PLC0415
        return icon_for(self.name, self.category, self.parent_name)


class ShoppingListOut(BaseModel):
    id: int
    created_at: datetime
    items: List[ShoppingItemOut] = []

    model_config = {"from_attributes": True}


# ─── Meal plan ────────────────────────────────────────────────────────────────

class MealPlanCreate(BaseModel):
    recipe_id: int
    planned_date: date
    meal_type: MealType


class MealPlanOut(BaseModel):
    id: int
    recipe_id: int
    planned_date: date
    meal_type: MealType
    recipe: Optional[RecipeSummary] = None

    model_config = {"from_attributes": True}


class WeekMealPlan(BaseModel):
    """Mon–Sun view returned by GET /meal-plan."""
    week_start: date
    week_end: date
    entries: List[MealPlanOut]


# ─── Users ────────────────────────────────────────────────────────────────────

class UserOut(BaseModel):
    id: int
    clerk_id: str
    email: str
    display_name: Optional[str] = None
    role: UserRole
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class UserRoleUpdate(BaseModel):
    role: UserRole


# ─── Collections ──────────────────────────────────────────────────────────────

class CollectionCreate(BaseModel):
    name: str
    description: Optional[str] = None
    cover_image_url: Optional[str] = None


class CollectionUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    cover_image_url: Optional[str] = None


class CollectionOut(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    cover_image_url: Optional[str] = None
    created_at: datetime
    recipe_count: int

    model_config = {"from_attributes": True}


class PaginatedCollections(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[CollectionOut]


# ─── Pantry Items ─────────────────────────────────────────────────────────────

class PantryItemCreate(BaseModel):
    # May be a free-text line like "500g paneer" when quantity/unit are omitted
    normalized_name: str
    quantity: Optional[float] = None
    unit: Optional[str] = None
    category: Optional[str] = None
    expires_on: Optional[date] = None
    # Set when the item came from a scan; the confirmed name is remembered for next time
    barcode: Optional[str] = Field(None, pattern=r"^\d{6,14}$")
    # What was actually bought, e.g. "Heinz Tomato Ketchup" (the item name stays "ketchup")
    product_name: Optional[str] = Field(None, max_length=200)
    # Shopping-list item to tick off (and not import a second time)
    shopping_item_id: Optional[int] = None


class PantryItemUpdate(BaseModel):
    quantity: Optional[float] = None
    unit: Optional[str] = None
    category: Optional[str] = None
    expires_on: Optional[date] = None


class PantryItemOut(BaseModel):
    id: int
    normalized_name: str
    quantity: Optional[float] = None
    unit: Optional[str] = None
    category: Optional[str] = None
    expires_on: Optional[date] = None
    products: List[str] = []
    updated_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("products", mode="before")
    @classmethod
    def _no_null_products(cls, v):
        return v or []

    @computed_field
    @property
    def parent_name(self) -> Optional[str]:
        from app.services.ingredients import resolve  # noqa: PLC0415
        info = resolve(self.normalized_name)
        return info.parent if info else None

    @computed_field
    @property
    def icon(self) -> str:
        from app.services.ingredients import icon_for  # noqa: PLC0415
        return icon_for(self.normalized_name, self.category, self.parent_name)


class ShoppingMatch(BaseModel):
    """An unticked shopping-list item the scanned product could satisfy."""
    id: int
    name: str
    amount: Optional[float] = None
    unit: Optional[str] = None


class BarcodeLookup(BaseModel):
    barcode: str
    found: bool
    source: str                       # "remembered" | "openfoodfacts" | "none"
    name: Optional[str] = None
    product_name: Optional[str] = None   # "Heinz Tomato Ketchup" — name is the generic "ketchup"
    shopping_matches: List[ShoppingMatch] = []
    brand: Optional[str] = None
    quantity: Optional[float] = None  # pack size
    unit: Optional[str] = None
    category: Optional[str] = None
    shelf_life_days: Optional[int] = None
    suggested_expiry: Optional[date] = None


class PantryImportResult(BaseModel):
    added: int
    merged: int
    skipped: int
    tidied: int = 0                   # ticked items already scanned into the pantry, just removed from the list
    items: List[PantryItemOut]


# ─── Receipt photo → pantry ───────────────────────────────────────────────────

class ReceiptLine(BaseModel):
    """One food line read from a receipt, mapped to a pantry item for the user to review."""
    text: str                                     # the line as printed ("RISPENTOMATEN")
    product_name: Optional[str] = None            # what was bought, in the receipt's language
    name: str                                     # English generic pantry name ("tomato")
    parent_name: Optional[str] = None
    category: Optional[str] = None
    quantity: Optional[float] = None
    unit: Optional[str] = None
    shelf_life_days: Optional[int] = None
    suggested_expiry: Optional[date] = None       # counted from the purchase date
    shopping_matches: List[ShoppingMatch] = []
    # Probably added already (scanned in the shop within the last day): starts unticked in the review
    possible_duplicate: bool = False

    @computed_field
    @property
    def icon(self) -> str:
        from app.services.ingredients import icon_for  # noqa: PLC0415
        return icon_for(self.name, self.category, self.parent_name)


class ReceiptParse(BaseModel):
    store: Optional[str] = None
    purchase_date: date                           # the date the expiry estimates count from
    date_from_receipt: bool = False               # False: not readable on the photo, today was used
    lines: List[ReceiptLine]


class PantryBulkCreate(BaseModel):
    items: List[PantryItemCreate] = Field(..., min_length=1, max_length=60)


class PantryBulkEntry(BaseModel):
    """What happened to one submitted item, in the order they were sent."""
    item: PantryItemOut
    merged: bool                                  # folded into an existing pantry row
    ticked_shopping_item_id: Optional[int] = None
    product_name: Optional[str] = None


class PantryBulkResult(BaseModel):
    entries: List[PantryBulkEntry]
    added: int
    merged: int
    ticked: int


# ─── Cook from Pantry ─────────────────────────────────────────────────────────

class CookableRecipe(RecipeSummary):
    match_percentage: float       # 0.0–1.0
    matched_ingredients: int
    total_ingredients: int          # basics (salt, oil…) are not counted
    missing_ingredients: List[str] = []


# ─── Webhooks ─────────────────────────────────────────────────────────────────

class HAWebhookPayload(BaseModel):
    """Home Assistant webhook payload — extend as needed."""
    event: str
    data: Optional[dict] = None
