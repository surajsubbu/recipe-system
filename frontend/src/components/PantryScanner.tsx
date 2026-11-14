"use client";

import { useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { CheckIcon, XMarkIcon } from "@heroicons/react/24/outline";
import { pantryApi } from "@/lib/api";
import type { BarcodeLookup, PantryItem } from "@/lib/types";
import { cn } from "@/lib/utils";
import { BarcodeScanner } from "@/components/BarcodeScanner";
import { IngredientIcon } from "@/components/IngredientIcon";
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
  onAdded: (item: PantryItem) => void;
  onClose: () => void;
}) {
  const { getToken } = useAuth();
  const [code, setCode] = useState<string | null>(null);
  const [lookup, setLookup] = useState<BarcodeLookup | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [added, setAdded] = useState<PantryItem[]>([]);
  const [manual, setManual] = useState("");

  const [name, setName] = useState("");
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
      setQty(result.quantity != null ? String(result.quantity) : "1");
      setUnit(result.unit ?? "");
      setExpiry(result.suggested_expiry ?? "");
      setExpiryEdited(false);
    } catch (err) {
      if (id !== requestId.current) return;
      setError(err instanceof Error ? err.message : "Couldn't look that up.");
      setLookup({
        barcode, found: false, source: "none", name: null, brand: null, quantity: null,
        unit: null, category: null, shelf_life_days: null, suggested_expiry: null,
      });
      setName("");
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
        },
        token
      );
      onAdded(item);
      setAdded((prev) => [item, ...prev.filter((i) => i.id !== item.id)]);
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
        <button
          onClick={onClose}
          className="rounded-xl border border-border bg-card px-4 py-1.5 text-sm font-medium text-foreground"
        >
          Done{added.length > 0 ? ` (${added.length})` : ""}
        </button>
      </div>

      <BarcodeScanner onDetect={handleCode} paused={active} className="h-[34vh] min-h-[200px] flex-shrink-0" />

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
                  {added.map((item) => (
                    <li key={item.id} className="flex items-center gap-2 px-3 py-2">
                      <IngredientIcon icon={item.icon} category={item.category} size="sm" />
                      <span className="min-w-0 flex-1 truncate text-sm capitalize text-foreground">
                        {item.normalized_name}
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
                  <input
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Name, e.g. tomato ketchup"
                    aria-label="Name"
                    className={cn(field, "col-span-6")}
                    autoFocus={!lookup.found}
                  />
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
    </div>
  );
}
