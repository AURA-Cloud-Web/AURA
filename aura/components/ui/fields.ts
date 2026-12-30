/** One look for every form field and its label. */
export const inputClass =
  "w-full rounded-lg border border-border bg-card px-3 py-2 text-sm text-foreground placeholder:text-quiet disabled:opacity-60"
export const labelClass = "mb-1 block text-xs font-medium text-aura-navy-soft"
/** A tappable choice in a small set: a year, a time, a person. */
export const choiceClass = (chosen: boolean) =>
  `rounded-xl border px-3.5 py-2.5 text-sm font-medium transition-colors ${
    chosen
      ? "border-accent-foreground bg-accent text-accent-foreground"
      : "border-input bg-card text-aura-navy-soft hover:border-hover-line hover:bg-accent"
  }`
