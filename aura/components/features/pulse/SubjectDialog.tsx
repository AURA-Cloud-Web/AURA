"use client"

import { useEffect, useState } from "react"
import Link from "next/link"
import { PenLine, X } from "lucide-react"
import { ErrorNotice } from "@/components/ui/aura-primitives"
import { Button, buttonVariants } from "@/components/ui/button"
import { Dialog } from "@/components/ui/dialog"
import { RowsSkeleton } from "@/components/ui/skeleton"
import { getUserMessage } from "@/lib/errors"
import { pulse, type PulseSubject, type SubjectReviews } from "@/lib/pulse"
import { RatingBar, reviewCount } from "./Rating"
import { ReportEntry } from "./ReportEntry"

const DETAIL_NAMES = { workload: "Workload", grading: "Grading", exams: "Exam difficulty" } as const

const monthName = (month: string) =>
  new Intl.DateTimeFormat("en-IN", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${month}-01T00:00:00Z`))

/** Everything students said about one course, professor or food place. */
export function SubjectDialog({ subject, minReviews, onClose }: { subject: PulseSubject; minReviews: number; onClose: () => void }) {
  const [found, setFound] = useState<SubjectReviews | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    pulse<SubjectReviews>(`/subject?${new URLSearchParams({ id: subject.id })}`, { signal: controller.signal })
      .then(setFound)
      .catch((err) => { if (!controller.signal.aborted) setError(getUserMessage(err, "The reviews didn't load. Please try again.")) })
    return () => controller.abort()
  }, [subject.id, attempt])

  const food = subject.category === "food"
  const details = found ? (Object.keys(DETAIL_NAMES) as (keyof typeof DETAIL_NAMES)[]).filter((key) => found.details[key] !== undefined) : []

  return (
    <Dialog
      label={subject.title}
      onClose={onClose}
      className="mx-auto mb-0 mt-auto max-h-[88dvh] w-full max-w-full overflow-hidden rounded-t-2xl border border-border p-0 sm:my-auto sm:max-w-lg sm:rounded-2xl"
    >
      <div className="flex max-h-[88dvh] flex-col">
        <div className="flex items-start justify-between gap-3 px-5 pt-5">
          <div className="min-w-0">
            <h2 className="text-balance text-lg font-semibold tracking-tight text-foreground">{subject.title}</h2>
            {subject.code && subject.code !== subject.title ? <p className="text-sm text-aura-slate">{subject.code}</p> : null}
          </div>
          <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close" className="-mr-2 -mt-1">
            <X aria-hidden="true" />
          </Button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-5 pt-3">
          {error ? (
            <ErrorNotice onRetry={() => { setError(null); setAttempt((n) => n + 1) }}>{error}</ErrorNotice>
          ) : !found ? (
            <RowsSkeleton label="Loading reviews…" rows={3} className="px-0" />
          ) : (
            <>
              {found.rating !== null ? (
                <div className="flex items-center gap-3">
                  <span className="text-3xl font-semibold tabular-nums tracking-tight text-foreground">{found.rating.toFixed(1)}</span>
                  <div className="space-y-1">
                    <RatingBar value={found.rating} />
                    <p className="text-xs text-aura-slate">out of 5, {reviewCount(found.n)}{food ? " today" : ""}</p>
                  </div>
                </div>
              ) : (
                <p className="text-sm text-aura-slate">
                  {found.n === 0
                    ? food ? "Nobody has reviewed this in the last 24 hours." : "Nobody has reviewed this yet."
                    : `${reviewCount(found.n)} so far. The average shows once there are ${minReviews}.`}
                </p>
              )}

              {details.length > 0 ? (
                <dl className="mt-4 grid grid-cols-3 gap-3 rounded-xl bg-muted p-3">
                  {details.map((key) => (
                    <div key={key}>
                      <dt className="text-xs text-aura-slate">{DETAIL_NAMES[key]}</dt>
                      <dd className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">{found.details[key]?.toFixed(1)} of 5</dd>
                    </div>
                  ))}
                </dl>
              ) : null}

              {found.reviews.length > 0 ? (
                <ul className="mt-4 divide-y divide-border border-t border-border">
                  {found.reviews.map((review) => (
                    <li key={review.id} className="py-3.5">
                      <p className="whitespace-pre-wrap text-pretty text-sm leading-relaxed text-aura-navy-soft [overflow-wrap:anywhere]">{review.body}</p>
                      <p className="mt-1.5 text-xs text-quiet">
                        <span className="font-semibold text-foreground">{review.rating} of 5</span>
                        {review.dish ? `, ${review.dish}` : ""}
                        {food ? ", in the last day" : `, ${monthName(review.month)}`}
                      </p>
                      <ReportEntry kind="review" id={review.id} />
                    </li>
                  ))}
                </ul>
              ) : null}
            </>
          )}
        </div>

        <div className="border-t border-border p-4 pb-[calc(1rem+env(safe-area-inset-bottom))]">
          <Link href={`/pulse/write?${new URLSearchParams({ id: subject.id })}`} className={buttonVariants({ className: "w-full" })}>
            <PenLine aria-hidden="true" /> Write a review
          </Link>
        </div>
      </div>
    </Dialog>
  )
}
