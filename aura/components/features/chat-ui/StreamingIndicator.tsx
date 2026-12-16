import { BrandMark } from "@/components/ui/brand-mark"

export function StreamingIndicator({ thinkingStep }: { thinkingStep?: string }) {
  const displayText = thinkingStep || "Waiting for AURA…"

  return (
    <div role="status" className="msg-enter flex items-center gap-3.5 py-0.5">
      <div className="thinking-mark-halo shrink-0">
        <span className="thinking-orbit-ring" aria-hidden="true" />
        <BrandMark className="relative z-[1] size-8" isActive />
      </div>

      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-3.5 items-end gap-[3px]" aria-hidden="true">
            <span
              className="thinking-wave-bar bg-primary"
              style={{ animationDelay: "0ms" }}
            />
            <span
              className="thinking-wave-bar bg-[#ff9220] dark:bg-[#ffb941]"
              style={{ animationDelay: "140ms" }}
            />
            <span
              className="thinking-wave-bar bg-accent-foreground"
              style={{ animationDelay: "280ms" }}
            />
          </div>

          <span
            key={displayText}
            className="text-shimmer loading-msg-fade truncate text-sm font-medium"
          >
            {displayText}
          </span>
        </div>

        <div className="thinking-progress-track" aria-hidden="true">
          <div className="thinking-progress-bar" />
        </div>
      </div>
    </div>
  )
}
