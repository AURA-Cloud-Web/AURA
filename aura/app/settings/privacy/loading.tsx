export default function Loading() {
  return (
    <div className="flex h-[100dvh] items-center justify-center bg-aura-canvas text-aura-slate">
      <div className="flex items-center gap-2.5 rounded-xl border border-border bg-card px-4 py-2.5 shadow-sm">
        <span className="size-2 animate-pulse rounded-full bg-primary" />
        <span className="text-sm font-medium">Loading privacy settings…</span>
      </div>
    </div>
  )
}
