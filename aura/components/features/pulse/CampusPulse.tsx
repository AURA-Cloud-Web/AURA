"use client"

import { useEffect, useState } from "react"
import Link from "next/link"
import { ChevronRight, Megaphone, PenLine, Search } from "lucide-react"
import { EmptyState, ErrorNotice, FilterChips, PageHeading } from "@/components/ui/aura-primitives"
import { buttonVariants } from "@/components/ui/button"
import { inputClass } from "@/components/ui/fields"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { getUserMessage } from "@/lib/errors"
import { findSubjects, pulse, PulseRequestError, type PulseBoard, type PulseSubject, type RatedCategory, type RatedSubject } from "@/lib/pulse"
import { HostelProblems } from "./HostelProblems"
import { RatingBar, reviewCount } from "./Rating"
import { SubjectDialog } from "./SubjectDialog"

const TABS: { value: RatedCategory; label: string }[] = [
  { value: "professor", label: "Professors" },
  { value: "course", label: "Courses" },
  { value: "food", label: "Food today" },
]

const EMPTY: Record<RatedCategory, { title: string; text: string }> = {
  professor: { title: "No professor reviews yet", text: "Write the first one and help the students who come after you." },
  course: { title: "No course reviews yet", text: "Tell others how the workload, grading and exams were." },
  food: { title: "No food reviews today", text: "Food reviews are only shown for 24 hours. How was your last meal?" },
}

const WRITE = "/pulse/write"

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

function Row({ item, minReviews, onOpen }: { item: RatedSubject; minReviews: number; onOpen: () => void }) {
  const title = item.dish ? capital(item.dish) : item.title
  const under = item.dish ? item.title : item.code !== item.title ? item.code : null
  const missing = minReviews - item.n
  return (
    <li>
      <button type="button" onClick={onOpen} className="flex min-h-16 w-full items-center gap-3 px-4 py-3 text-left transition-colors hover:bg-muted sm:px-5">
        <span className="min-w-0 flex-1">
          <span className="block text-pretty text-sm font-semibold text-foreground">{title}</span>
          {under ? <span className="block text-xs text-aura-slate">{under}</span> : null}
        </span>
        {item.rating !== null ? (
          <span className="flex shrink-0 items-center gap-3">
            <span className="flex flex-col items-end gap-1">
              <RatingBar value={item.rating} />
              <span className="text-xs text-quiet">{reviewCount(item.n)}</span>
            </span>
            <span className="w-8 text-right text-lg font-semibold tabular-nums tracking-tight text-foreground">
              <span className="sr-only">Rated </span>{item.rating.toFixed(1)}<span className="sr-only"> out of 5</span>
            </span>
          </span>
        ) : (
          <span className="shrink-0 text-right text-xs text-aura-slate">{reviewCount(item.n)}, {missing} more needed</span>
        )}
        <ChevronRight className="size-4 shrink-0 text-quiet" aria-hidden="true" />
      </button>
    </li>
  )
}

function SearchResults({ text, onOpen }: { text: string; onOpen: (subject: PulseSubject) => void }) {
  const [result, setResult] = useState<{ text: string; found?: PulseSubject[]; error?: string } | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    const timer = setTimeout(() => {
      findSubjects(text, undefined, controller.signal)
        .then((found) => setResult({ text, found }))
        .catch((err) => { if (!controller.signal.aborted) setResult({ text, error: getUserMessage(err, "The search didn't work. Please try again.") }) })
    }, 250)
    return () => { clearTimeout(timer); controller.abort() }
  }, [text])

  if (!result) return <CardsSkeleton label="Searching…" count={1} cardClassName="h-24" />
  if (result.error) return <ErrorNotice>{result.error}</ErrorNotice>
  if (!result.found?.length) {
    return <p role="status" className="rounded-2xl border border-dashed border-input px-6 py-8 text-center text-sm text-aura-slate">Nothing matches “{result.text}”. Try a course code or a full name.</p>
  }
  return (
    <ul aria-label="Search results" className="divide-y divide-border overflow-hidden rounded-2xl border border-border bg-card">
      {result.found.map((subject) => (
        <li key={subject.id}>
          <button type="button" onClick={() => onOpen(subject)} className="flex min-h-14 w-full items-center gap-3 px-4 py-2.5 text-left transition-colors hover:bg-muted sm:px-5">
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-semibold text-foreground">{subject.title}</span>
              <span className="block text-xs text-aura-slate">
                {subject.category === "professor" ? "Professor" : subject.category === "food" ? "Food place" : subject.code !== subject.title ? `Course ${subject.code}` : "Course"}
              </span>
            </span>
            <ChevronRight className="size-4 shrink-0 text-quiet" aria-hidden="true" />
          </button>
        </li>
      ))}
    </ul>
  )
}

/** What students say, to read first and add to second. */
export function CampusPulse({ isAdmin = false }: { isAdmin?: boolean }) {
  const [board, setBoard] = useState<PulseBoard | null>(null)
  const [error, setError] = useState<{ message: string; off: boolean } | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [tab, setTab] = useState<RatedCategory>("professor")
  const [typed, setTyped] = useState("")
  const [open, setOpen] = useState<PulseSubject | null>(null)
  const search = typed.trim()

  useEffect(() => {
    const controller = new AbortController()
    pulse<PulseBoard>("", { signal: controller.signal })
      .then(setBoard)
      .catch((err) => {
        if (controller.signal.aborted) return
        setError({ message: getUserMessage(err, "Campus Pulse didn't load. Please try again."), off: err instanceof PulseRequestError && err.status === 404 })
      })
    return () => controller.abort()
  }, [attempt])

  const rows = board?.[tab] ?? []
  const rated = rows.filter((row) => row.rating !== null)
  const waiting = rows.filter((row) => row.rating === null)
  const list = (items: RatedSubject[], label: string) => (
    <ul aria-label={label} className="divide-y divide-border overflow-hidden rounded-2xl border border-border bg-card">
      {items.map((item) => <Row key={`${item.id}:${item.dish}`} item={item} minReviews={board!.min_reviews} onOpen={() => setOpen(item)} />)}
    </ul>
  )

  return (
    <WorkspaceShell section="dashboard" activeHref="/pulse" title="Campus Pulse" subtitle="What students say about life at DAU" showAdminLink={isAdmin} showPulse>
      {error?.off ? (
        <EmptyState icon={Megaphone} title="Campus Pulse is switched off right now" action={<Link href="/" className={buttonVariants({ variant: "outline" })}>Go to chat</Link>}>
          Reviews and hostel problems will be back here once it is switched on.
        </EmptyState>
      ) : (
        <>
          <PageHeading title="Reviews from students" description="Honest reviews from DAU students. Names are never shown.">
            <Link href={WRITE} className={buttonVariants()}><PenLine aria-hidden="true" /> Write a review</Link>
          </PageHeading>

          {error ? (
            <ErrorNotice className="mt-5" onRetry={() => { setError(null); setAttempt((n) => n + 1) }}>{error.message}</ErrorNotice>
          ) : !board ? (
            <CardsSkeleton className="mt-5" label="Loading Campus Pulse…" />
          ) : (
            <div className="mt-5 grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_22rem] lg:gap-6">
              <section aria-label="Reviews" className="min-w-0 space-y-4">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-quiet" aria-hidden="true" />
                  <input
                    type="search"
                    value={typed}
                    onChange={(event) => setTyped(event.target.value)}
                    placeholder="Find a professor, course or food place"
                    aria-label="Find a professor, course or food place"
                    maxLength={80}
                    className={`${inputClass} pl-9`}
                  />
                </div>
                {search.length >= 2 ? (
                  <SearchResults text={search} onOpen={setOpen} />
                ) : (
                  <>
                    <FilterChips label="What to show" options={TABS} value={tab} onChange={setTab} />
                    {rows.length === 0 ? (
                      <EmptyState icon={Megaphone} title={EMPTY[tab].title} action={<Link href={`${WRITE}?about=${tab}`} className={buttonVariants({ variant: "outline" })}>Write a review</Link>}>
                        {EMPTY[tab].text}
                      </EmptyState>
                    ) : null}
                    {rated.length > 0 ? list(rated, "Highest rated") : null}
                    {waiting.length > 0 ? (
                      <div>
                        <h3 className="mb-2 text-sm font-semibold text-foreground">Waiting for more reviews</h3>
                        {list(waiting, "Waiting for more reviews")}
                      </div>
                    ) : null}
                  </>
                )}
              </section>
              <HostelProblems issues={board.issues} onChange={(issues) => setBoard({ ...board, issues })} />
            </div>
          )}
        </>
      )}
      {open ? <SubjectDialog subject={open} minReviews={board?.min_reviews ?? 3} onClose={() => setOpen(null)} /> : null}
    </WorkspaceShell>
  )
}
