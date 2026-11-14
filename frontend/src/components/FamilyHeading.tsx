/** Thin heading that groups ingredients of one family (cheese: feta, cheddar…). */
export function FamilyHeading({ family, icon }: { family: string; icon: string }) {
  return (
    <div className="flex items-center gap-2 px-4 pt-3">
      <span aria-hidden="true" className="text-sm">{icon}</span>
      <h3 className="font-heading text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-foreground">
        {family}
      </h3>
      <span className="h-px flex-1 bg-border" aria-hidden="true" />
    </div>
  );
}
