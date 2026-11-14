import { categoryMeta, cn } from "@/lib/utils";

interface IngredientIconProps {
  /** Emoji from the API (`icon` field); falls back to the category's icon */
  icon?: string | null;
  category?: string | null;
  size?: "sm" | "md";
  className?: string;
}

/**
 * Round chip with the ingredient's emoji, tinted by its shopping category so
 * every row looks consistent — even when an ingredient only has a category icon.
 */
export function IngredientIcon({ icon, category, size = "md", className }: IngredientIconProps) {
  const meta = categoryMeta(category);
  return (
    <span
      aria-hidden="true"
      title={meta.label}
      className={cn(
        "flex flex-shrink-0 items-center justify-center rounded-full leading-none",
        size === "md" ? "h-8 w-8 text-base" : "h-6 w-6 text-xs",
        className
      )}
      style={{
        backgroundColor: `hsl(${meta.hue} 60% 50% / 0.14)`,
        boxShadow: `inset 0 0 0 1px hsl(${meta.hue} 60% 55% / 0.35)`,
      }}
    >
      {icon || meta.icon}
    </span>
  );
}
