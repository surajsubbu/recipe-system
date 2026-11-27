/**
 * Typed API client for the Recipe System backend.
 *
 * Client-side only — use apiFetch() with a Clerk JWT from useAuth().getToken().
 * Throws ApiError on non-2xx responses.
 */

import { BACKEND_URL } from "./utils";
import type {
  Recipe,
  RecipeCreate,
  RecipeUpdate,
  PaginatedRecipes,
  CookableRecipe,
  Tag,
  IngestJobOut,
  IngestRequest,
  ShoppingList,
  ShoppingItem,
  ShoppingItemCreate,
  ShoppingItemUpdate,
  MealPlan,
  MealPlanCreate,
  WeekMealPlan,
  MealPlanShoppingResult,
  User,
  UserRoleUpdate,
  InviteRequest,
  DetailedHealth,
  Collection,
  CollectionCreate,
  CollectionUpdate,
  PaginatedCollections,
  BarcodeLookup,
  PantryItem,
  PantryImportResult,
  PantryItemCreate,
  PantryItemUpdate,
  PantryBulkResult,
  ReceiptParse,
} from "./types";

// ─── Config ───────────────────────────────────────────────────────────────────

const BACKEND = BACKEND_URL;

// ─── Error class ──────────────────────────────────────────────────────────────

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string
  ) {
    super(message);
    this.name = "ApiError";
  }
}

// ─── Core fetchers ────────────────────────────────────────────────────────────

async function handleResponse<T>(res: Response): Promise<T> {
  if (res.ok) {
    // 204 No Content — return null cast to T
    if (res.status === 204) return null as unknown as T;
    return res.json() as Promise<T>;
  }
  let message = res.statusText;
  try {
    const body = await res.json();
    message = formatDetail(body?.detail) ?? message;
  } catch {
    // ignore parse error
  }
  throw new ApiError(res.status, message);
}

/**
 * FastAPI sends `detail` as a string, or as a list of validation errors
 * ({ loc, msg }) for 422s — turn either into readable text.
 */
function formatDetail(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : null))
      .filter(Boolean)
      .map((m) => (m as string).replace(/^Value error, /, ""));
    return msgs.length ? msgs.join(" · ") : null;
  }
  return null;
}

/**
 * Client-side fetch — pass the Clerk token obtained via `useAuth().getToken()`.
 */
export async function apiFetch<T>(
  path: string,
  token: string | null,
  options: RequestInit = {}
): Promise<T> {
  // A FormData body needs the browser to set its own multipart Content-Type (with the boundary)
  const isForm = typeof FormData !== "undefined" && options.body instanceof FormData;
  const headers: Record<string, string> = {
    ...(isForm ? {} : { "Content-Type": "application/json" }),
    ...(options.headers as Record<string, string>),
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(`${BACKEND}${path}`, { ...options, headers });
  return handleResponse<T>(res);
}

// ─── Recipes ──────────────────────────────────────────────────────────────────

export const recipesApi = {
  list: (
    params: {
      page?: number;
      page_size?: number;
      search?: string;
      tag?: string;
      cuisine?: string;
    },
    token: string | null
  ): Promise<PaginatedRecipes> => {
    const qs = new URLSearchParams();
    if (params.page) qs.set("page", String(params.page));
    if (params.page_size) qs.set("page_size", String(params.page_size));
    if (params.search) qs.set("search", params.search);
    if (params.tag) qs.append("tags", params.tag);  // backend expects "tags" query param
    if (params.cuisine) qs.set("cuisine", params.cuisine);
    return apiFetch<PaginatedRecipes>(
      `/recipes${qs.toString() ? `?${qs}` : ""}`,
      token
    );
  },

  get: (id: number, token: string | null): Promise<Recipe> =>
    apiFetch<Recipe>(`/recipes/${id}`, token),

  tags: (token: string | null): Promise<Tag[]> =>
    apiFetch<Tag[]>("/recipes/tags", token),

  cuisines: (token: string | null): Promise<{ cuisine: string; count: number }[]> =>
    apiFetch<{ cuisine: string; count: number }[]>("/recipes/cuisines", token),

  create: (data: RecipeCreate, token: string | null): Promise<Recipe> =>
    apiFetch<Recipe>("/recipes", token, {
      method: "POST",
      body: JSON.stringify(data),
    }),

  update: (
    id: number,
    data: RecipeUpdate,
    token: string | null
  ): Promise<Recipe> =>
    apiFetch<Recipe>(`/recipes/${id}`, token, {
      method: "PUT",
      body: JSON.stringify(data),
    }),

  delete: (id: number, token: string | null): Promise<void> =>
    apiFetch<void>(`/recipes/${id}`, token, { method: "DELETE" }),

  cookable: (token: string | null, limit = 30): Promise<CookableRecipe[]> =>
    apiFetch<CookableRecipe[]>(`/recipes/cookable?limit=${limit}`, token),
};

// ─── Ingest ───────────────────────────────────────────────────────────────────

export const ingestApi = {
  start: (data: IngestRequest, token: string | null): Promise<IngestJobOut> =>
    apiFetch<IngestJobOut>("/ingest", token, {
      method: "POST",
      body: JSON.stringify(data),
    }),

  status: (jobId: string, token: string | null): Promise<IngestJobOut> =>
    apiFetch<IngestJobOut>(`/ingest/${jobId}`, token),
};

// ─── Shopping List ────────────────────────────────────────────────────────────

export const shoppingApi = {
  get: (token: string | null): Promise<ShoppingList> =>
    apiFetch<ShoppingList>("/shopping-list", token),

  generateFromRecipe: (
    recipeId: number,
    token: string | null,
    excludeIds?: number[]
  ): Promise<ShoppingList> => {
    const qs = excludeIds && excludeIds.length > 0
      ? `?${excludeIds.map((id) => `exclude_ids=${id}`).join("&")}`
      : "";
    return apiFetch<ShoppingList>(`/shopping-list/generate/${recipeId}${qs}`, token, {
      method: "POST",
    });
  },

  /** Add one typed item; the server splits amount/unit and picks the category */
  addItem: (data: ShoppingItemCreate, token: string | null): Promise<ShoppingItem> =>
    apiFetch<ShoppingItem>("/shopping-list/items", token, {
      method: "POST",
      body: JSON.stringify(data),
    }),

  updateItem: (
    itemId: number,
    data: ShoppingItemUpdate,
    token: string | null
  ): Promise<ShoppingItem> =>
    apiFetch<ShoppingItem>(`/shopping-list/items/${itemId}`, token, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),

  removeItem: (itemId: number, token: string | null): Promise<void> =>
    apiFetch<void>(`/shopping-list/items/${itemId}`, token, {
      method: "DELETE",
    }),

  /** Returns nothing (204) — refetch the list afterwards */
  clearChecked: (token: string | null): Promise<void> =>
    apiFetch<void>("/shopping-list/clear-checked", token, {
      method: "DELETE",
    }),

  clearAll: (token: string | null): Promise<void> =>
    apiFetch<void>("/shopping-list/clear", token, {
      method: "DELETE",
    }),
};

// ─── Meal Plan ────────────────────────────────────────────────────────────────

export const mealPlanApi = {
  getWeek: (weekOf: string, token: string | null): Promise<WeekMealPlan> =>
    apiFetch<WeekMealPlan>(`/meal-plan?week_of=${weekOf}`, token),

  add: (data: MealPlanCreate, token: string | null): Promise<MealPlan> =>
    apiFetch<MealPlan>("/meal-plan", token, {
      method: "POST",
      body: JSON.stringify(data),
    }),

  remove: (id: number, token: string | null): Promise<void> =>
    apiFetch<void>(`/meal-plan/${id}`, token, { method: "DELETE" }),

  generateShoppingList: (
    startDate: string,
    endDate: string,
    token: string | null
  ): Promise<MealPlanShoppingResult> =>
    apiFetch<MealPlanShoppingResult>(
      `/meal-plan/shopping-list?start_date=${startDate}&end_date=${endDate}`,
      token,
      { method: "POST" }
    ),
};

// ─── Users (admin) ────────────────────────────────────────────────────────────

export const usersApi = {
  me: (token: string | null): Promise<User> =>
    apiFetch<User>("/users/me", token),

  list: (token: string | null): Promise<User[]> =>
    apiFetch<User[]>("/users", token),

  updateRole: (
    userId: number,
    data: UserRoleUpdate,
    token: string | null
  ): Promise<User> =>
    apiFetch<User>(`/users/${userId}/role`, token, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),

  invite: (data: InviteRequest, token: string | null): Promise<void> =>
    apiFetch<void>("/users/invite", token, {
      method: "POST",
      body: JSON.stringify(data),
    }),
};

// ─── Collections ──────────────────────────────────────────────────────────────

export const collectionsApi = {
  list: (
    token: string | null,
    page: number = 1,
    pageSize: number = 20
  ): Promise<PaginatedCollections> =>
    apiFetch<PaginatedCollections>(
      `/collections?page=${page}&page_size=${pageSize}`,
      token
    ),

  get: (id: number, token: string | null): Promise<Collection> =>
    apiFetch<Collection>(`/collections/${id}`, token),

  create: (data: CollectionCreate, token: string | null): Promise<Collection> =>
    apiFetch<Collection>("/collections", token, {
      method: "POST",
      body: JSON.stringify(data),
    }),

  update: (
    id: number,
    data: CollectionUpdate,
    token: string | null
  ): Promise<Collection> =>
    apiFetch<Collection>(`/collections/${id}`, token, {
      method: "PUT",
      body: JSON.stringify(data),
    }),

  delete: (id: number, token: string | null): Promise<void> =>
    apiFetch<void>(`/collections/${id}`, token, {
      method: "DELETE",
    }),

  listRecipes: (
    id: number,
    token: string | null,
    page: number = 1,
    pageSize: number = 20
  ): Promise<PaginatedRecipes> =>
    apiFetch<PaginatedRecipes>(
      `/collections/${id}/recipes?page=${page}&page_size=${pageSize}`,
      token
    ),

  addRecipe: (
    collectionId: number,
    recipeId: number,
    token: string | null
  ): Promise<void> =>
    apiFetch<void>(`/collections/${collectionId}/recipes/${recipeId}`, token, {
      method: "POST",
    }),

  removeRecipe: (
    collectionId: number,
    recipeId: number,
    token: string | null
  ): Promise<void> =>
    apiFetch<void>(`/collections/${collectionId}/recipes/${recipeId}`, token, {
      method: "DELETE",
    }),
};

// ─── Pantry Items ─────────────────────────────────────────────────────────────

export const pantryApi = {
  list: (token: string | null): Promise<Record<string, PantryItem[]>> =>
    apiFetch<Record<string, PantryItem[]>>("/pantry", token),

  create: (data: PantryItemCreate, token: string | null): Promise<PantryItem> =>
    apiFetch<PantryItem>("/pantry/items", token, {
      method: "POST",
      body: JSON.stringify(data),
    }),

  update: (
    id: number,
    data: PantryItemUpdate,
    token: string | null
  ): Promise<PantryItem> =>
    apiFetch<PantryItem>(`/pantry/items/${id}`, token, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),

  delete: (id: number, token: string | null): Promise<void> =>
    apiFetch<void>(`/pantry/items/${id}`, token, {
      method: "DELETE",
    }),

  clear: (token: string | null): Promise<void> =>
    apiFetch<void>("/pantry/clear", token, {
      method: "DELETE",
    }),

  lookupBarcode: (code: string, token: string | null): Promise<BarcodeLookup> =>
    apiFetch<BarcodeLookup>(`/pantry/barcode/${encodeURIComponent(code)}`, token),

  /** Photos of one receipt (1–3) → reviewable pantry lines. Nothing is saved server-side. */
  readReceipt: (
    files: File[],
    token: string | null,
    signal?: AbortSignal
  ): Promise<ReceiptParse> => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    return apiFetch<ReceiptParse>("/pantry/receipt", token, { method: "POST", body: form, signal });
  },

  /** Add several reviewed items in one go (same merging as `create`) */
  createBulk: (items: PantryItemCreate[], token: string | null): Promise<PantryBulkResult> =>
    apiFetch<PantryBulkResult>("/pantry/items/bulk", token, {
      method: "POST",
      body: JSON.stringify({ items }),
    }),

  importFromShoppingList: (
    token: string | null
  ): Promise<PantryImportResult> =>
    apiFetch<PantryImportResult>("/pantry/import-shopping-list", token, {
      method: "POST",
    }),
};

// ─── Health ───────────────────────────────────────────────────────────────────

export const healthApi = {
  detailed: (): Promise<DetailedHealth> =>
    fetch(`${BACKEND}/health/detailed`).then((r) =>
      handleResponse<DetailedHealth>(r)
    ),
};
