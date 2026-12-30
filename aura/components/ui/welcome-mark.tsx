import { BrandMark } from "@/components/ui/brand-mark"
import { cn } from "@/lib/utils"

// Each page curves back to the same spine. Skip alternate lines on small screens.
function pageLines(offset: number, count: number) {
  return Array.from({ length: count }, (_, line) => {
    const i = offset + line * 2
    return `M${5 * i} ${92 - 4 * i} C${85 + 4 * i} ${78 - 3 * i} 187 ${44 - 4 * i} 284 91`
  }).join(" ")
}

const pages = (
  <>
    <path d={pageLines(0, 10)} />
    <path className="hidden sm:block" d={pageLines(1, 9)} />
  </>
)

/** AURA's mark between the pages of an open book. */
export function WelcomeMark({ className }: { className?: string }) {
  return (
    <div aria-hidden="true" className={cn("welcome-mark mx-auto flex max-w-xl items-end justify-center gap-2 sm:gap-3 [@media(max-height:530px)]:hidden", className)}>
      <svg viewBox="0 0 284 100" className="min-w-0 flex-1 text-chart-2">
        {pages}
      </svg>
      <BrandMark className="size-12 sm:size-16" />
      <svg viewBox="0 0 284 100" className="min-w-0 flex-1 -scale-x-100 text-primary">
        {pages}
      </svg>
    </div>
  )
}
