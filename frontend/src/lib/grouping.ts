import { CATEGORY_ORDER, displayAmount } from "@/lib/utils";

/** Anything that sits in a category and can belong to an ingredient family. */
export interface Groupable {
  name: string;
  category: string | null;
  parent_name: string | null;
}

export type FamilyRow<T> =
  | { kind: "item"; item: T }
  | { kind: "family"; family: string; items: T[] };

export function groupByCategory<T extends { category: string | null }>(
  items: T[]
): Map<string | null, T[]> {
  const map = new Map<string | null, T[]>();
  for (const item of items) {
    const key = item.category;
    if (!map.has(key)) map.set(key, []);
    map.get(key)!.push(item);
  }
  return map;
}

export function sortedCategories<K extends string | null>(
  grouped: Map<K, unknown>
): K[] {
  return Array.from(grouped.keys()).sort((a, b) => {
    const ai = CATEGORY_ORDER.indexOf(a ?? "other");
    const bi = CATEGORY_ORDER.indexOf(b ?? "other");
    return (ai === -1 ? 999 : ai) - (bi === -1 ? 999 : bi);
  });
}

/**
 * Within one category, gather items of the same family (feta, cheddar → cheese)
 * under a thin heading. A lone family member stays a plain row and shows its
 * family as a small label instead.
 */
export function groupByFamily<T extends Groupable>(items: T[]): FamilyRow<T>[] {
  const families = new Map<string, T[]>();
  for (const item of items) {
    const key = (item.parent_name ?? item.name).toLowerCase();
    if (!families.has(key)) families.set(key, []);
    families.get(key)!.push(item);
  }
  return Array.from(families, ([family, members]): FamilyRow<T> =>
    members.length > 1
      ? { kind: "family", family, items: members }
      : { kind: "item", item: members[0] }
  );
}

export function amountText(amount: number | null, unit: string | null): string {
  if (amount == null) return unit ?? "";
  return unit ? `${displayAmount(amount)} ${unit}` : displayAmount(amount);
}
