import { Suspense } from "react"
import { ChatShell } from "@/components/features/chat-ui/ChatShell"
import { BrandMark } from "@/components/ui/brand-mark"

function ChatFallback() {
  return (
    <div className="flex h-[100dvh] flex-col items-center justify-center gap-3 bg-[#f5f8ff] text-[#566a8f]">
      <BrandMark className="size-12 animate-pulse" />
      <span className="text-sm font-medium tracking-wide text-[#243656]">Loading AURA…</span>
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
