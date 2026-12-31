"use client"

import { useState } from "react"
import Link from "next/link"
import { Check, Hand, Loader2 } from "lucide-react"
import { SectionHeading } from "@/components/ui/aura-primitives"
import { Button, buttonVariants } from "@/components/ui/button"
import { shortDay } from "@/lib/labels"
import { FIXED_VOTES, ISSUE_KINDS, pulse, type HostelIssue } from "@/lib/pulse"
import { getErrorMessage, toastError, toastSuccess } from "@/lib/toast"
import { ReportEntry } from "./ReportEntry"

export function HostelProblems({ issues, onChange }: { issues: HostelIssue[]; onChange: (issues: HostelIssue[]) => void }) {
  const [busy, setBusy] = useState<string | null>(null)

  const vote = async (issue: HostelIssue, answer: "confirm" | "resolve") => {
    setBusy(`${issue.id}:${answer}`)
    try {
      const { issues: next } = await pulse<{ issues: HostelIssue[] }>(`/issues/${issue.id}/votes`, { method: "POST", body: { vote: answer } })
      onChange(next)
      toastSuccess(
        answer === "confirm" ? "Added. More reports help it get noticed."
          : next.some((one) => one.id === issue.id) ? `Thanks. It closes when ${FIXED_VOTES} students say it is fixed.`
            : "Marked as fixed.",
      )
    } catch (err) {
      toastError(getErrorMessage(err, "Your answer wasn't saved. Please try again."))
    } finally {
      setBusy(null)
    }
  }

  return (
    <section aria-label="Hostel problems" className="rounded-2xl border border-border bg-card">
      <div className="p-4 sm:p-5">
        <SectionHeading title="Hostel problems" subtitle="Reported by students in the last 14 days." />
      </div>
      {issues.length > 0 ? (
        <ul className="divide-y divide-border border-t border-border">
          {issues.map((issue) => (
            <li key={issue.id} className="p-4 sm:px-5">
              <div className="flex items-baseline justify-between gap-3">
                <h3 className="text-sm font-semibold text-foreground">
                  {ISSUE_KINDS.find((kind) => kind.value === issue.kind && kind.value !== "other")?.label ?? "Other problem"}, {issue.place}
                </h3>
                <span className="shrink-0 text-xs text-quiet">{shortDay(issue.created_at)}</span>
              </div>
              {issue.location ? <p className="text-xs text-aura-slate">{issue.location}</p> : null}
              <p className="mt-1.5 text-pretty text-sm text-aura-navy-soft [overflow-wrap:anywhere]">{issue.summary}</p>
              <p className="mt-1.5 text-xs text-aura-slate">
                <span className="font-semibold text-foreground">
                  {issue.confirmations} {issue.confirmations === 1 ? "student has" : "students have"} this problem.
                </span>
                {issue.resolved_votes > 0 ? ` ${issue.resolved_votes} of ${FIXED_VOTES} needed say it is fixed.` : ""}
              </p>
              <div className="mt-2.5 flex flex-wrap gap-2">
                <Button variant="outline" size="sm" disabled={busy !== null || issue.i_confirmed} onClick={() => void vote(issue, "confirm")}>
                  {busy === `${issue.id}:confirm` ? <Loader2 className="animate-spin" /> : issue.i_confirmed ? <Check aria-hidden="true" /> : <Hand aria-hidden="true" />}
                  {issue.i_confirmed ? "You reported this" : "I have this too"}
                </Button>
                <Button variant="ghost" size="sm" disabled={busy !== null || issue.i_resolved} onClick={() => void vote(issue, "resolve")}>
                  {busy === `${issue.id}:resolve` ? <Loader2 className="animate-spin" /> : null}
                  {issue.i_resolved ? "You said it is fixed" : "It's fixed"}
                </Button>
              </div>
              <ReportEntry kind="issue" id={issue.id} />
            </li>
          ))}
        </ul>
      ) : (
        <p className="border-t border-border px-4 py-6 text-center text-sm text-aura-slate sm:px-5">No open problems right now.</p>
      )}
      <div className="border-t border-border p-4 sm:px-5">
        <Link href="/pulse/write?about=hostel" className={buttonVariants({ variant: "outline", className: "w-full" })}>
          Report a hostel problem
        </Link>
      </div>
    </section>
  )
}
