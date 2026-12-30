import { cn } from "@/lib/utils"

/** Five blocks filled up to the rating, so 3.7 looks different from 4. */
export function RatingBar({ value, className }: { value: number; className?: string }) {
  return (
    <span aria-hidden="true" className={cn("flex gap-0.5", className)}>
      {[0, 1, 2, 3, 4].map((block) => (
        <span key={block} className="h-2 w-4 overflow-hidden rounded-[3px] bg-border">
          <span className="block h-full bg-chart-2" style={{ width: `${Math.min(1, Math.max(0, value - block)) * 100}%` }} />
        </span>
      ))}
    </span>
  )
}

export const reviewCount = (n: number) => `${n} ${n === 1 ? "review" : "reviews"}`
