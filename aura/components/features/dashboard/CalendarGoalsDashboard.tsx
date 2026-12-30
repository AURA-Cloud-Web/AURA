"use client"

import { useState } from "react"
import Link from "next/link"
import { Headset, Loader2, Plus, Target } from "lucide-react"
import { EmptyState, ErrorNotice, FilterChips, PageHeading } from "@/components/ui/aura-primitives"
import { Button, buttonVariants } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field-error"
import { inputClass, labelClass } from "@/components/ui/fields"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { AUTOMATION_NAMES, humanize } from "@/lib/labels"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { useSchedulingGoals } from "@/hooks/use-scheduling-goals"
import type { AutomationLevel, GoalStatus } from "@/lib/chat-types"
import { GoalCardItem } from "./GoalCardItem"
import { GoalHistory, GoalRecommendationsPanel } from "./GoalRecommendationsPanel"

export function CalendarGoalsDashboard({
  enabled = true,
  goalsState,
}: {
  enabled?: boolean
  goalsState?: ReturnType<typeof useSchedulingGoals>
}) {
  const [statusFilter, setStatusFilter] = useState<GoalStatus | "ALL">("ALL")
  const [showCreate, setShowCreate] = useState(false)
  const [title, setTitle] = useState("")
  const [subject, setSubject] = useState("")
  const [targetHours, setTargetHours] = useState("6")
  const [sessionMinutes, setSessionMinutes] = useState("60")
  const [deadline, setDeadline] = useState("")
  const [priority, setPriority] = useState("3")
  const [goalAutoLevel, setGoalAutoLevel] = useState<AutomationLevel>(0)
  const { show, clearEdited, field, error: fieldError } = useFieldErrors<"title" | "hours" | "session" | "deadline">()
  const internalState = useSchedulingGoals({ enabled: enabled && !goalsState })
  const {
    goals, pendingApprovals, recommendations, notifications, actionHistory,
    automationPolicy, loading, hasLoadedOnce, refreshing, creating, busyGoalId, error, refetch,
    createGoal, updateGoal, runGoalAction, markNotificationRead, disableAutomation,
  } = goalsState ?? internalState

  const statuses = [...new Set(goals.map((g) => g.status))]
  // The last goal with a status can leave the list while that status is chosen.
  const shownStatus = statusFilter !== "ALL" && statuses.includes(statusFilter) ? statusFilter : "ALL"
  const filteredGoals = shownStatus === "ALL" ? goals : goals.filter((g) => g.status === shownStatus)

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    const cleanTitle = title.trim()
    const hours = Number(targetHours)
    const sessionMin = Number(sessionMinutes)
    const deadlineDate = deadline ? new Date(`${deadline}T23:59:00`) : null
    const pastDeadline = deadlineDate && !(deadlineDate.getTime() >= Date.now())
    if (!show({
      title: cleanTitle.length < 3 ? "Please enter a goal title (at least 3 characters)." : undefined,
      deadline: pastDeadline ? "Deadline must be a valid future date." : undefined,
      hours: !(hours > 0 && hours <= 200) ? "Target hours must be between 1 and 200." : undefined,
      session: !(sessionMin >= 15 && sessionMin <= 240) ? "Session duration must be between 15 and 240 minutes." : undefined,
    })) return
    const ok = await createGoal({
      title: cleanTitle,
      subject: subject.trim() || undefined,
      target_minutes: Math.round(hours * 60),
      preferred_session_minutes: Math.round(sessionMin),
      deadline_at: deadlineDate ? deadlineDate.toISOString() : undefined,
      priority: Number(priority) || 3,
      automation_level: goalAutoLevel,
    })
    if (ok) {
      setTitle("")
      setSubject("")
      setDeadline("")
      setShowCreate(false)
    }
  }

  const currentLevel = automationPolicy?.automation_level ?? 0
  const isDisabled = Boolean(automationPolicy?.automation_disabled)

  return (
    <div className="space-y-6">
      <PageHeading title="Study goals" description="Say how many hours you need and by when. AURA finds free time around your classes." refreshing={refreshing}>
        <Link href="/book?topic=goal" className={buttonVariants({ variant: "outline" })}>
          <Headset aria-hidden="true" /> Set goal by chat
        </Link>
        <Button onClick={() => setShowCreate((v) => !v)}>
          <Plus aria-hidden="true" /> New goal
        </Button>
      </PageHeading>

      {error ? <ErrorNotice onRetry={() => void refetch()}>{error}</ErrorNotice> : null}

      {showCreate ? (
        <form noValidate onChange={clearEdited} onSubmit={(e) => void handleCreateSubmit(e)} className="rounded-2xl border border-border bg-card p-4 sm:p-5">
          <h3 className="mb-4 text-base font-semibold tracking-tight text-foreground">New goal</h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <label>
                <span className={labelClass}>Goal title</span>
                <input
                  {...field("title")}
                  type="text"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="Finish ML revision before Friday"
                  className={inputClass}
                />
              </label>
              <FieldError {...fieldError("title")} />
            </div>
            <label>
              <span className={labelClass}>Subject (optional)</span>
              <input
                type="text"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                placeholder="Machine Learning"
                className={inputClass}
              />
            </label>
            <div>
              <label>
                <span className={labelClass}>Deadline (optional)</span>
                <input
                  {...field("deadline")}
                  type="date"
                  value={deadline}
                  onChange={(e) => setDeadline(e.target.value)}
                  className={inputClass}
                />
              </label>
              <FieldError {...fieldError("deadline")} />
            </div>
            <div>
              <label>
                <span className={labelClass}>Hours needed</span>
                <input
                  {...field("hours")}
                  type="number"
                  min={1}
                  max={200}
                  value={targetHours}
                  onChange={(e) => setTargetHours(e.target.value)}
                  className={inputClass}
                />
              </label>
              <FieldError {...fieldError("hours")} />
            </div>
            <div>
              <label>
                <span className={labelClass}>Session length in minutes</span>
                <input
                  {...field("session")}
                  type="number"
                  min={15}
                  max={240}
                  step={15}
                  value={sessionMinutes}
                  onChange={(e) => setSessionMinutes(e.target.value)}
                  className={inputClass}
                />
              </label>
              <FieldError {...fieldError("session")} />
            </div>
            <label>
              <span className={labelClass}>Priority, 1 to 5</span>
              <input
                type="number"
                min={1}
                max={5}
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
                className={inputClass}
              />
            </label>
            <label>
              <span className={labelClass}>How much AURA may do</span>
              <select
                value={goalAutoLevel}
                onChange={(e) => setGoalAutoLevel(Number(e.target.value) as AutomationLevel)}
                className={inputClass}
              >
                {([0, 1, 2] as const).map((level) => (
                  <option key={level} value={level}>{AUTOMATION_NAMES[level]}</option>
                ))}
              </select>
            </label>
          </div>
          <div className="mt-4 flex gap-2">
            <Button type="submit" disabled={creating}>
              {creating ? <Loader2 className="animate-spin" /> : null}
              Create goal
            </Button>
            <Button variant="ghost" onClick={() => setShowCreate(false)}>Cancel</Button>
          </div>
        </form>
      ) : null}

      <GoalRecommendationsPanel
        pendingApprovals={pendingApprovals}
        recommendations={recommendations}
        notifications={notifications}
        busyGoalId={busyGoalId}
        onGoalAction={runGoalAction}
        onDismissNotification={markNotificationRead}
      />

      <section aria-label="Scheduling goals" className="space-y-3">
        <FilterChips
          label="Show"
          value={shownStatus}
          onChange={setStatusFilter}
          options={[{ value: "ALL" as const, label: "All" }, ...statuses.map((value) => ({ value, label: humanize(value) }))]}
        />

        {loading && !hasLoadedOnce ? (
          <CardsSkeleton label="Loading scheduling goals…" cardClassName="h-44" />
        ) : filteredGoals.length === 0 ? (
          <EmptyState
            icon={Target}
            title="No study goals yet"
            action={showCreate ? null : <Button onClick={() => setShowCreate(true)}><Plus aria-hidden="true" /> New goal</Button>}
          >
            Try &ldquo;10 hours of ML revision before Friday&rdquo;. AURA plans the sessions and tells you when something clashes.
          </EmptyState>
        ) : (
          <div className="divide-y divide-border rounded-2xl border border-border bg-card">
            {filteredGoals.map((goal) => (
              <GoalCardItem
                key={goal.goal_id}
                goal={goal}
                busy={busyGoalId === goal.goal_id}
                onAction={runGoalAction}
                onUpdate={updateGoal}
              />
            ))}
          </div>
        )}
      </section>

      <GoalHistory items={actionHistory} />

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-muted px-4 py-3 text-sm">
        <p className="text-aura-navy-soft">
          {isDisabled
            ? "Automation is off. AURA changes nothing by itself."
            : `${AUTOMATION_NAMES[currentLevel] ?? `Automation level ${currentLevel}`}.`}
        </p>
        <div className="flex items-center gap-1">
          <Link href="/settings/calendar#automation" className={buttonVariants({ variant: "ghost", size: "sm" })}>
            Change
          </Link>
          {isDisabled || currentLevel === 0 ? null : (
            <Button variant="destructive" size="sm" onClick={() => void disableAutomation()}>
              Turn off
            </Button>
          )}
        </div>
      </div>
    </div>
  )
}
