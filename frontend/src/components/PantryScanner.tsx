"use client";

import { useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { CheckIcon, ReceiptPercentIcon, XMarkIcon } from "@heroicons/react/24/outline";
import { pantryApi } from "@/lib/api";
import type { BarcodeLookup, PantryItem } from "@/lib/types";
import { cn } from "@/lib/utils";
import { BarcodeScanner } from "@/components/BarcodeScanner";
import { IngredientIcon } from "@/components/IngredientIcon";
import { ReceiptImport } from "@/components/ReceiptImport";
import { amountText } from "@/lib/grouping";

const SOURCE_LABEL: Record<BarcodeLookup["source"], string> = {
  remembered: "Remembered from a previous scan",
  openfoodfacts: "Found on Open Food Facts",
  none: "Not found — type a name and it will be remembered",
};

const field =
  "w-full rounded-xl border border-border bg-muted px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none";

/**
 * Full-screen scanner: camera on top, a confirm sheet underneath. Nothing is
 * added until "Add" is tapped, so the estimated expiry can be corrected first.
 */
export function PantryScanner({
  onAdded,
  onClose,
}: {
  /** `tickedItemId` is the shopping-list item that was ticked off by this scan, if any */
  onAdded: (item: PantryItem, tickedItemId: number | null, productName: string | null) => void;
  onClose: () => void;
}) {
  const { getToken } = useAuth();
  const [code, setCode] = useState<string | null>(null);
  const [lookup, setLookup] = useState<BarcodeLookup | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [added, setAdded] = useState<{ item: PantryItem; product: string | null; ticked: boolean }[]>([]);
  const [tickId, setTickId] = useState<number | null>(null);
  const [manual, setManual] = useState("");
  const [receipt, setReceipt] = useState(false);

  const [name, setName] = useState("");
  const [product, setProduct] = useState("");
  const [qty, setQty] = useState("1");
  const [unit, setUnit] = useState("");
  const [expiry, setExpiry] = useState("");
  const [expiryEdited, setExpiryEdited] = useState(false);

  const requestId = useRef(0);
  const active = code !== null;

  async function handleCode(raw: string) {
    const barcode = raw.trim();
    if (active || !/^\d{6,14}$/.test(barcode)) return;
    const id = ++requestId.current;
    setCode(barcode);
    setLookup(null);
    setError(null);
    setLoading(true);
    try {
      const token = await getToken();
      const result = await pantryApi.lookupBarcode(barcode, token);
      if (id !== requestId.current) return; // skipped while loading
      setLookup(result);
      setName(result.name ?? "");
      setProduct(result.product_name ?? "");
      setQty(result.quantity != null ? String(result.quantity) : "1");
      setUnit(result.unit ?? "");
      setExpiry(result.suggested_expiry ?? "");
      setExpiryEdited(false);
      setTickId(result.shopping_matches[0]?.id ?? null);
    } catch (err) {
      if (id !== requestId.current) return;
      setError(err instanceof Error ? err.message : "Couldn't look that up.");
      setLookup({
        barcode, found: false, source: "none", name: null, product_name: null, shopping_matches: [],
        brand: null, quantity: null, unit: null, category: null, shelf_life_days: null,
        suggested_expiry: null,
      });
      setTickId(null);
      setName("");
      setProduct("");
      setQty("1");
      setUnit("");
      setExpiry("");
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }

  function reset() {
    requestId.current++;
    setCode(null);
    setLookup(null);
    setLoading(false);
    setError(null);
    setManual("");
  }

  async function add() {
    if (!code || !name.trim() || saving) return;
    setSaving(true);
    setError(null);
    try {
      const token = await getToken();
      const parsed = parseFloat(qty);
      const item = await pantryApi.create(
        {
          normalized_name: name.trim(),
          quantity: Number.isFinite(parsed) && parsed > 0 ? parsed : undefined,
          unit: unit.trim() || undefined,
          category: lookup?.category ?? undefined,
          expires_on: expiry || undefined,
          barcode: code,
          product_name: product.trim() || undefined,
          shopping_item_id: tickId ?? undefined,
        },
        token
      );
      onAdded(item, tickId, product.trim() || null);
      setAdded((prev) => [
        { item, product: product.trim() || null, ticked: tickId !== null },
        ...prev.filter((a) => a.item.id !== item.id),
      ]);
      reset();
    } catch (err) {
      setError(err instanceof Error ? `Couldn't add it: ${err.message}` : "Couldn't add it.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Scan items into the pantry"
      className="fixed inset-0 z-[60] flex flex-col bg-background"
    >
      <div className="flex items-center justify-between px-4 py-3">
        <h2 className="text-base font-semibold text-foreground">Scan items</h2>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setReceipt(true)}
            className="flex items-center gap-1.5 rounded-xl border border-border bg-card px-3 py-1.5 text-sm font-medium text-foreground"
          >
            <ReceiptPercentIcon className="h-4 w-4" aria-hidden="true" />
            Receipt
          </button>
          <button
            onClick={onClose}
            className="rounded-xl border border-border bg-card px-4 py-1.5 text-sm font-medium text-foreground"
          >
            Done{added.length > 0 ? ` (${added.length})` : ""}
          </button>
        </div>
      </div>

      {/* Unmounted while the receipt flow is open so the camera is free for the phone's own camera app */}
      {!receipt && (
        <BarcodeScanner onDetect={handleCode} paused={active} className="h-[34vh] min-h-[200px] flex-shrink-0" />
      )}
      {receipt && <div className="h-[34vh] min-h-[200px] flex-shrink-0" aria-hidden="true" />}

      <div className="flex-1 overflow-y-auto px-4 pb-8 pt-4">
        {!active ? (
          <>
            <p className="text-sm text-muted-foreground">
              Point the camera at a product's barcode. You can check the details before it goes in the pantry.
            </p>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                handleCode(manual);
              }}
              className="mt-4 flex gap-2"
            >
              <input
                type="text"
                inputMode="numeric"
                value={manual}
                onChange={(e) => setManual(e.target.value.replace(/\D/g, ""))}
                placeholder="Or type the barcode number"
                aria-label="Barcode number"
                autoComplete="off"
                className={field}
              />
              <button
                type="submit"
                disabled={!/^\d{6,14}$/.test(manual)}
                className="flex-shrink-0 rounded-xl border border-border bg-card px-4 text-sm font-medium text-foreground disabled:opacity-40"
              >
                Look up
              </button>
            </form>

            {added.length > 0 && (
              <section className="mt-6">
                <h3 className="mb-2 font-heading text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-foreground">
                  Added this trip
                </h3>
                <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
                  {added.map(({ item, product, ticked }) => (
                    <li key={item.id} className="flex items-center gap-2 px-3 py-2">
                      <IngredientIcon icon={item.icon} category={item.category} size="sm" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm capitalize text-foreground">
                          {item.normalized_name}
                        </span>
                        {(product || ticked) && (
                          <span className="block truncate text-xs text-muted-foreground">
                            {product}
                            {product && ticked ? " · " : ""}
                            {ticked ? "ticked on your list" : ""}
                          </span>
                        )}
                      </span>
                      <span className="text-xs tabular-nums text-muted-foreground">
                        {amountText(item.quantity, item.unit)}
                      </span>
                      <CheckIcon className="h-4 w-4 flex-shrink-0 text-primary" aria-hidden="true" />
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </>
        ) : (
          <div className="animate-slide-up rounded-2xl border border-border bg-card p-4">
            {loading || !lookup ? (
              <p className="py-6 text-center text-sm text-muted-foreground">Looking up {code}…</p>
            ) : (
              <>
                <div className="mb-3 flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-xs text-muted-foreground">
                      {lookup.brand ? `${lookup.brand} · ` : ""}
                      {code}
                    </p>
                    <p
                      className={cn(
                        "mt-0.5 text-xs",
                        lookup.found ? "text-primary" : "text-warning"
                      )}
                    >
                      {SOURCE_LABEL[lookup.source]}
                    </p>
                  </div>
                  <button onClick={reset} aria-label="Skip this product" className="text-muted-foreground hover:text-foreground">
                    <XMarkIcon className="h-5 w-5" aria-hidden="true" />
                  </button>
                </div>

                <div className="grid grid-cols-6 gap-2">
                  <label className="col-span-6 text-xs text-muted-foreground">
                    Product
                    <input
                      type="text"
                      value={product}
                      onChange={(e) => setProduct(e.target.value)}
                      placeholder="e.g. Heinz Tomato Ketchup"
                      className={cn(field, "mt-1 font-semibold")}
                    />
                  </label>
                  <label className="col-span-6 text-xs text-muted-foreground">
                    Save in pantry as
                    <input
                      type="text"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="e.g. ketchup"
                      className={cn(field, "mt-1")}
                      autoFocus={!lookup.found}
                    />
                  </label>
                  <input
                    type="number"
                    value={qty}
                    onChange={(e) => setQty(e.target.value)}
                    placeholder="Qty"
                    aria-label="Quantity"
                    min="0"
                    step="any"
                    className={cn(field, "col-span-2")}
                  />
                  <input
                    type="text"
                    value={unit}
                    onChange={(e) => setUnit(e.target.value)}
                    placeholder="unit (g, ml…)"
                    aria-label="Unit"
                    className={cn(field, "col-span-4")}
                  />
                  <label className="col-span-6 text-xs text-muted-foreground">
                    Use by
                    <input
                      type="date"
                      value={expiry}
                      onChange={(e) => {
                        setExpiry(e.target.value);
                        setExpiryEdited(true);
                      }}
                      className={cn(field, "mt-1")}
                    />
                  </label>
                </div>

                <p className="mt-2 text-xs text-muted-foreground">
                  {expiryEdited
                    ? "Using your date."
                    : lookup.shelf_life_days
                      ? `Estimated from typical shelf life (~${lookup.shelf_life_days} days). Change it if the pack says otherwise.`
                      : "No estimate for this product — add a date if you want a reminder."}
                </p>

                {lookup.shopping_matches.length > 0 && (
                  <fieldset className="mt-4 rounded-xl border border-primary/30 bg-primary/5 p-3">
                    <legend className="px-1 text-xs font-medium text-primary">Tick on your shopping list</legend>
                    {lookup.shopping_matches.map((m) => (
                      <label key={m.id} className="flex items-center gap-2 py-1 text-sm text-foreground">
                        <input
                          type="radio"
                          name="tick"
                          checked={tickId === m.id}
                          onChange={() => setTickId(m.id)}
                          className="accent-[hsl(var(--primary))]"
                        />
                        <span className="capitalize">{m.name}</span>
                        {m.amount != null && (
                          <span className="text-xs tabular-nums text-muted-foreground">{amountText(m.amount, m.unit)}</span>
                        )}
                      </label>
                    ))}
                    <label className="flex items-center gap-2 py-1 text-sm text-muted-foreground">
                      <input
                        type="radio"
                        name="tick"
                        checked={tickId === null}
                        onChange={() => setTickId(null)}
                        className="accent-[hsl(var(--primary))]"
                      />
                      Don't tick anything
                    </label>
                  </fieldset>
                )}

                {error && (
                  <p className="mt-3 rounded-xl border border-red-500/30 bg-red-500/10 p-2 text-xs text-red-400">{error}</p>
                )}

                <div className="mt-4 flex gap-2">
                  <button
                    onClick={reset}
                    className="flex-1 rounded-xl border border-border py-2.5 text-sm font-medium text-muted-foreground"
                  >
                    Skip
                  </button>
                  <button
                    onClick={add}
                    disabled={!name.trim() || saving}
                    className="flex-1 rounded-xl bg-primary py-2.5 text-sm font-semibold text-primary-foreground disabled:opacity-40"
                  >
                    {saving ? "Adding…" : "Add to pantry"}
                  </button>
                </div>
              </>
            )}
          </div>
        )}
      </div>

      {receipt && (
        <ReceiptImport
          onAdded={onAdded}
          onClose={() => setReceipt(false)}
          onDone={onClose}
        />
      )}
    </div>
  );
}
