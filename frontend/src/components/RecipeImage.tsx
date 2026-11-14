"use client";

import Image from "next/image";
import { useState } from "react";
import { cn, imageSrc } from "@/lib/utils";

interface RecipeImageProps {
  src?: string | null;
  /** Recipe or collection name — used for alt text and the placeholder initial */
  title: string;
  sizes: string;
  priority?: boolean;
  className?: string;
  /** Size of the placeholder initial */
  placeholderSize?: "sm" | "md" | "lg";
}

/**
 * Recipe photo that fills its (relative, sized) parent. Falls back to a
 * themed placeholder when there is no image or the image fails to load.
 */
export function RecipeImage({
  src,
  title,
  sizes,
  priority,
  className,
  placeholderSize = "md",
}: RecipeImageProps) {
  const [failed, setFailed] = useState(false);
  const url = imageSrc(src);

  if (!url || failed) {
    return <ImagePlaceholder title={title} size={placeholderSize} />;
  }

  return (
    <Image
      src={url}
      alt={title}
      fill
      sizes={sizes}
      priority={priority}
      className={cn("object-cover", className)}
      onError={() => setFailed(true)}
    />
  );
}

/** Dark steel plate with a neon initial — matches the app's scanline background. */
export function ImagePlaceholder({
  title,
  size = "md",
}: {
  title: string;
  size?: "sm" | "md" | "lg";
}) {
  const initial = title.trim().charAt(0).toUpperCase() || "·";
  return (
    <div
      aria-hidden="true"
      className="absolute inset-0 flex items-center justify-center overflow-hidden bg-card"
      style={{
        backgroundImage:
          "radial-gradient(circle at 30% 20%, hsl(var(--primary) / 0.18), transparent 60%)," +
          "repeating-linear-gradient(135deg, transparent 0 10px, hsl(var(--border) / 0.35) 10px 11px)",
      }}
    >
      <span
        className={cn(
          "font-heading font-bold leading-none text-primary/70",
          size === "sm" && "text-sm",
          size === "md" && "text-5xl",
          size === "lg" && "text-7xl"
        )}
        style={{ textShadow: "0 0 18px hsl(var(--primary) / 0.45)" }}
      >
        {initial}
      </span>
    </div>
  );
}
