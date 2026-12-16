import { BrandMark } from "@/components/ui/brand-mark"

export function StreamingIndicator({ thinkingStep }: { thinkingStep?: string }) {
  return (
    <div role="status" className="flex items-center gap-3 text-sm font-medium text-aura-slate">
      <BrandMark className="size-8" isActive />
      {thinkingStep || "Waiting for AURA…"}
      <span className="chat-v2-dot size-1.5 rounded-full bg-primary" aria-hidden />
    </div>
  )
}
