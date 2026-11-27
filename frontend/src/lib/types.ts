// ─── Enums ────────────────────────────────────────────────────────────────────

export type UserRole = "admin" | "user";

export type MealType = "breakfast" | "lunch" | "dinner" | "snack";

export type IngestStatus = "pending" | "running" | "done" | "failed";

/** Shopping categories — see INGREDIENT_CATEGORIES in lib/utils.ts */
export type IngredientCategory =
  | "vegetables"
  | "herbs"
  | "fruit"
  | "dairy"
  | "plant_based"
  | "meat_fish"
  | "legumes"
  | "grains"
  | "whole_spices"
  | "ground_spices"
  | "nuts"
  | "condiments"
  | "frozen"
  | "basics"
  | "other";

// ─── Core Models ──────────────────────────────────────────────────────────────

export interface Tag {
  id: number;
  name: string;
}

export interface Ingredient {
  id: number;
  name: string;
  amount: number | null;
  unit: string | null;
  normalized_name: string | null;
  parent_name?: string | null;
  category: IngredientCategory | null;
  section: string | null;
  /** Emoji chosen by the backend from its ingredient dictionary */
  icon: string;
}

export interface Step {
  id: number;
  order: number;
  instruction: string;
  timer_seconds: number | null;
  video_timestamp_seconds: number | null;
  section: string | null;
}

export interface Recipe {
  id: number;
  title: string;
  description: string | null;
  source_url: string | null;
  secondary_source_url: string | null;
  image_url: string | null;
  prep_time_minutes: number | null;
  cook_time_minutes: number | null;
  servings: number | null;
  calories_per_serving: number | null;
  cuisine: string | null;
  difficulty: string | null;
  transcript: string | null;
  created_at: string; // ISO datetime
  updated_at: string | null; // ISO datetime
  ingredients: Ingredient[];
  steps: Step[];
  tags: Tag[];
}

export interface RecipeSummary {
  id: number;
  title: string;
  description: string | null;
  source_url: string | null;
  secondary_source_url: string | null;
  image_url: string | null;
  prep_time_minutes: number | null;
  cook_time_minutes: number | null;
  servings: number | null;
  calories_per_serving: number | null;
  cuisine: string | null;
  difficulty: string | null;
  tags: Tag[];
  created_at: string;
}

export interface CookableRecipe extends RecipeSummary {
  match_percentage: number
  matched_ingredients: number
  total_ingredients: number
  missing_ingredients: string[]
}

export interface PaginatedRecipes {
  items: RecipeSummary[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

// ─── Create / Update payloads ─────────────────────────────────────────────────

export interface IngredientCreate {
  name: string;
  amount?: number | null;
  unit?: string | null;
  section?: string | null;
}

export interface StepCreate {
  order: number;
  instruction: string;
  timer_seconds?: number | null;
  video_timestamp_seconds?: number | null;
  section?: string | null;
}

export interface RecipeCreate {
  title: string;
  description?: string | null;
  source_url?: string | null;
  image_url?: string | null;
  prep_time_minutes?: number | null;
  cook_time_minutes?: number | null;
  servings?: number | null;
  calories_per_serving?: number | null;
  cuisine?: string | null;
  difficulty?: string | null;
  ingredients?: IngredientCreate[];
  steps?: StepCreate[];
  tags?: string[]; // tag names
}

export type RecipeUpdate = Partial<RecipeCreate>;

// ─── Ingest ───────────────────────────────────────────────────────────────────

export interface IngestJobOut {
  job_id: string;
  status: IngestStatus;
  progress: string | null;
  recipe_id: number | null;
  error: string | null;
}

export interface IngestRequest {
  url: string;
}

// ─── Shopping List ────────────────────────────────────────────────────────────

/** One recipe that asked for a shopping item, and how much of it */
export interface ShoppingItemSource {
  recipe_id: number;
  recipe_title: string | null;
  amount: number | null;
  unit: string | null;
  /** The recipe's own wording, e.g. "feta, crumbled" */
  ingredient_name: string | null;
}

export interface ShoppingItem {
  id: number;
  name: string;
  /** Ingredient family, e.g. "cheese" for "feta" */
  parent_name: string | null;
  amount: number | null;
  unit: string | null;
  category: IngredientCategory | null;
  checked: boolean;
  /** What was actually bought, e.g. "Heinz Tomato Ketchup" — set when scanned */
  product_name: string | null;
  /** Already added to the pantry (scanned), so Import won't add it again */
  in_pantry: boolean;
  /** Empty for items typed in by hand */
  sources: ShoppingItemSource[];
  icon: string;
}

export interface ShoppingList {
  id: number;
  created_at: string;
  items: ShoppingItem[];
}

export interface ShoppingItemCreate {
  /** Free text is fine: "2 cups milk", "500g paneer", "toilet paper" */
  name: string;
  amount?: number | null;
  unit?: string | null;
  category?: string | null;
}

export interface ShoppingItemUpdate {
  checked?: boolean;
  name?: string;
  amount?: number | null;
  unit?: string | null;
}

// ─── Meal Plan ────────────────────────────────────────────────────────────────

export interface MealPlan {
  id: number;
  planned_date: string; // ISO date "YYYY-MM-DD"
  meal_type: MealType;
  recipe_id: number;
  /** null if the recipe was deleted in the meantime */
  recipe: RecipeSummary | null;
}

export interface MealPlanCreate {
  planned_date: string; // "YYYY-MM-DD"
  meal_type: MealType;
  recipe_id: number;
}

export interface WeekMealPlan {
  week_start: string; // "YYYY-MM-DD" Monday
  week_end: string;   // "YYYY-MM-DD" Sunday
  entries: MealPlan[];
}

export interface MealPlanShoppingResult {
  added: number;
  shopping_list_id?: number;
}

// ─── Users ────────────────────────────────────────────────────────────────────

export interface User {
  id: number;
  clerk_id: string;
  email: string;
  display_name: string | null;
  role: UserRole;
  created_at: string | null;
}

export interface UserRoleUpdate {
  role: UserRole;
}

export interface InviteRequest {
  email: string;
}

// ─── Collections ──────────────────────────────────────────────────────────────

export interface Collection {
  id: number;
  name: string;
  description: string | null;
  cover_image_url: string | null;
  created_at: string;
  recipe_count: number;
}

export interface CollectionCreate {
  name: string;
  description?: string | null;
  cover_image_url?: string | null;
}

export interface CollectionUpdate {
  name?: string | null;
  description?: string | null;
  cover_image_url?: string | null;
}

export interface PaginatedCollections {
  total: number;
  page: number;
  page_size: number;
  items: Collection[];
}

// ─── Pantry Items ─────────────────────────────────────────────────────────────

export interface PantryItem {
  id: number;
  normalized_name: string;
  parent_name: string | null;
  quantity: number | null;
  unit: string | null;
  category: string | null;
  expires_on: string | null;
  /** Products scanned for this item, e.g. ["Heinz Tomato Ketchup"] */
  products: string[];
  updated_at: string;
  icon: string;
}

export interface PantryImportResult {
  added: number;
  merged: number;
  skipped: number;
  tidied: number;
  items: PantryItem[];
}

export interface ShoppingMatch {
  id: number;
  name: string;
  amount: number | null;
  unit: string | null;
}

export interface BarcodeLookup {
  barcode: string;
  found: boolean;
  source: "remembered" | "openfoodfacts" | "none";
  name: string | null;
  /** What was bought ("Heinz Tomato Ketchup"); `name` is the generic item ("ketchup") */
  product_name: string | null;
  /** Unticked shopping-list items this product could cover, best first */
  shopping_matches: ShoppingMatch[];
  brand: string | null;
  quantity: number | null;
  unit: string | null;
  category: string | null;
  shelf_life_days: number | null;
  /** YYYY-MM-DD — an estimate, meant to be edited */
  suggested_expiry: string | null;
}

export interface PantryItemCreate {
  normalized_name: string;
  quantity?: number | null;
  unit?: string | null;
  category?: string | null;
  expires_on?: string | null;
  /** Set when the item came from a scan, so the name is remembered */
  barcode?: string | null;
  product_name?: string | null;
  /** Tick this shopping-list item and mark it as already in the pantry */
  shopping_item_id?: number | null;
}

/** One food line read from a receipt photo, already mapped to a pantry item for review */
export interface ReceiptLine {
  /** The line as printed ("RISPENTOMATEN") */
  text: string;
  /** What was bought, in the receipt's language ("Rispentomaten") */
  product_name: string | null;
  /** English generic pantry name ("tomato") */
  name: string;
  parent_name: string | null;
  category: string | null;
  quantity: number | null;
  unit: string | null;
  shelf_life_days: number | null;
  /** YYYY-MM-DD, counted from the purchase date — an estimate, meant to be edited */
  suggested_expiry: string | null;
  shopping_matches: ShoppingMatch[];
  /** Probably already added by scanning in the shop: starts unticked */
  possible_duplicate: boolean;
  icon: string;
}

export interface ReceiptParse {
  store: string | null;
  /** YYYY-MM-DD the expiry estimates count from */
  purchase_date: string;
  /** false: no usable date on the photo, today was used */
  date_from_receipt: boolean;
  lines: ReceiptLine[];
}

export interface PantryBulkEntry {
  item: PantryItem;
  merged: boolean;
  ticked_shopping_item_id: number | null;
  product_name: string | null;
}

export interface PantryBulkResult {
  entries: PantryBulkEntry[];
  added: number;
  merged: number;
  ticked: number;
}

export type PantryGrouped = Record<string, PantryItem[]>;

export interface PantryItemUpdate {
  quantity?: number | null;
  unit?: string | null;
  category?: string | null;
  expires_on?: string | null;
}

// ─── Health ───────────────────────────────────────────────────────────────────

export type HealthStatus = "healthy" | "degraded" | "unhealthy";

/** Per-service check as returned by GET /health/detailed */
export interface ServiceHealth {
  status: "ok" | "degraded" | "error";
  latency_ms?: number | null;
  detail?: string | null;
  error?: string | null;
  [extra: string]: unknown;
}

export interface DetailedHealth {
  service: string;
  overall: HealthStatus;
  checks: Record<string, ServiceHealth>;
}

// ─── API error ────────────────────────────────────────────────────────────────

export interface ApiError {
  detail: string;
  status: number;
}
