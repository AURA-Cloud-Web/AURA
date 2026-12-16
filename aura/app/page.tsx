import { Suspense } from "react"
import { ChatShell } from "@/components/features/chat-ui/ChatShell"
import { BrandMark } from "@/components/ui/brand-mark"

function ChatFallback() {
  return (
    <div className="flex h-[100dvh] flex-col items-center justify-center gap-3 bg-aura-canvas text-aura-slate">
      <BrandMark className="size-12 animate-pulse" />
      <span className="text-sm font-medium tracking-wide text-aura-navy-soft">Loading AURA…</span>
    </div>
  )
}

export default function Page() {
  return (
    <Suspense fallback={<ChatFallback />}>
      <ChatShell />
    </Suspense>
  )
}
