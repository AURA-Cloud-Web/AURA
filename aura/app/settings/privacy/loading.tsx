export default function Loading() {
  return (
    <div className="flex h-[100dvh] items-center justify-center bg-[#f5f8ff] text-[#566a8f]">
      <div className="flex items-center gap-2.5 rounded-xl border border-[#dce6f7] bg-white px-4 py-2.5 shadow-sm">
        <span className="size-2 animate-pulse rounded-full bg-[#2563eb]" />
        <span className="text-sm font-medium">Loading privacy settings…</span>
      </div>
    </div>
  )
}
