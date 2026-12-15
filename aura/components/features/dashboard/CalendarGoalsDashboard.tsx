"use client"

import { useState } from "react"
import Link from "next/link"
import { AlertTriangle, Bot, Loader2, Plus, ShieldOff, SlidersHorizontal, Target } from "lucide-react"
import { cn } from "@/lib/utils"
import { useSchedulingGoals } from "@/hooks/use-scheduling-goals"
import type { AutomationLevel, GoalStatus } from "@/lib/chat-types"
import { GoalCardItem } from "./GoalCardItem"
import { GoalRecommendationsPanel } from "./GoalRecommendationsPanel"

const STATUS_FILTERS: Array<GoalStatus | "ALL"> = [
  "ALL",
  "ACTIVE",
  "PAUSED",
  "COMPLETED",
  "BLOCKED",
  "EXPIRED",
  "CANCELLED",
]

const AUTOMATION_NAMES: Record<number, string> = {
  0: "Level 0 — Suggest Only",
  1: "Level 1 — Confirm Every Change",
  2: "Level 2 — Limited Automation",
  3: "Level 3 — Advanced Automation",
}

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
  const [formError, setFormError] = useState<string | null>(null)
  const internalState = useSchedulingGoals({ enabled: enabled && !goalsState })
  const {
    goals, pendingApprovals, recommendations, notifications, actionHistory,
    automationPolicy, loading, hasLoadedOnce, refreshing, creating, busyGoalId, error, refetch,
    createGoal, updateGoal, runGoalAction, markNotificationRead, disableAutomation,
  } = goalsState ?? internalState

  const filteredGoals =
    statusFilter === "ALL" ? goals : goals.filter((g) => g.status === statusFilter)

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    const cleanTitle = title.trim()
    const hours = Number(targetHours)
    const sessionMin = Number(sessionMinutes)
    if (cleanTitle.length < 3) {
      setFormError("Please enter a goal title (at least 3 characters).")
      return
    }
    if (!Number.isFinite(hours) || hours <= 0 || hours > 200) {
      setFormError("Target hours must be between 1 and 200.")
      return
    }
    if (!Number.isFinite(sessionMin) || sessionMin < 15 || sessionMin > 240) {
      setFormError("Session duration must be between 15 and 240 minutes.")
      return
    }
    const deadlineDate = deadline ? new Date(`${deadline}T23:59:00`) : null
    if (deadlineDate && (Number.isNaN(deadlineDate.getTime()) || deadlineDate.getTime() < Date.now())) {
      setFormError("Deadline must be a valid future date.")
      return
    }
    setFormError(null)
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
      {/* Automation & Quick Controls Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#dce6f7] bg-white p-4">
        <div className="flex flex-wrap items-center gap-2.5 text-xs">
          <Bot className="size-4 text-[#2563eb]" />
          <span className="font-semibold text-[#1e2f4d]">
            {isDisabled
              ? "Automation Disabled"
              : AUTOMATION_NAMES[currentLevel] ?? `Level ${currentLevel}`}
          </span>
          <Link
            href="/settings/calendar#automation"
            className="inline-flex items-center gap-1 rounded-lg border border-[#dce6f7] px-2 py-1 text-[11px] text-[#243656] hover:text-[#0b1b3b]"
          >
            <SlidersHorizontal className="size-3" /> Preferences &amp; Policy
          </Link>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {refreshing ? (
            <span className="inline-flex items-center gap-1 text-[10px] text-[#566a8f]">
              <Loader2 className="size-3 animate-spin" /> Updating…
            </span>
          ) : null}
          <button
            type="button"
            disabled={isDisabled && currentLevel === 0}
            onClick={() => void disableAutomation()}
            className="inline-flex items-center gap-1 rounded-xl border border-red-200 bg-red-50 px-3 py-1.5 text-xs font-medium text-red-600 hover:bg-red-100 disabled:opacity-50"
          >
            <ShieldOff className="size-3.5" /> Disable Automation
          </button>
          <button
            type="button"
            onClick={() => setShowCreate((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#2563eb] px-3.5 py-1.5 text-xs font-bold text-white hover:bg-[#1d4ed8] transition-opacity hover:opacity-90"
          >
            <Plus className="size-3.5" /> New Goal
          </button>
        </div>
      </div>

      {error ? (
        <div role="alert" className="flex items-start justify-between gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-red-700">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => void refetch()} className="shrink-0 font-semibold underline underline-offset-2 hover:text-[#0b1b3b]">
            Retry
          </button>
        </div>
      ) : null}

      {showCreate ? (
        <form noValidate onSubmit={(e) => void handleCreateSubmit(e)} className="rounded-2xl border border-blue-200 bg-white p-5">
          <h3 className="mb-3 flex items-center gap-2 text-sm font-bold text-[#0b1b3b]">
            <Target className="size-4 text-[#2563eb]" />
            Create Scheduling Goal
          </h3>
          {formError ? <p role="alert" className="mb-3 text-xs text-red-600">{formError}</p> : null}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="text-xs sm:col-span-2">
              <span className="mb-1 block font-semibold text-[#243656]">Goal Title</span>
              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g. Finish ML revision before Friday"
                className="w-full rounded-xl border border-[#dce6f7] bg-[#f8fbff] px-3 py-2 text-xs text-[#0b1b3b] placeholder:text-[#6b7fa3]"
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block font-semibold text-[#243656]">Subject (optional)</span>
              <input
                type="text"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                placeholder="e.g. Machine Learning"
                className="w-full rounded-xl border border-[#dce6f7] bg-[#f8fbff] px-3 py-2 text-xs text-[#0b1b3b] placeholder:text-[#6b7fa3]"
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block font-semibold text-[#243656]">Deadline (optional)</span>
              <input
                type="date"
                value={deadline}
                onChange={(e) => setDeadline(e.target.value)}
                className="w-full rounded-xl border border-[#dce6f7] bg-[#f8fbff] px-3 py-2 text-xs text-[#0b1b3b]"
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block font-semibold text-[#243656]">Target Hours</span>
              <input
                type="number"
                min={1}
                max={200}
                value={targetHours}
                onChange={(e) => setTargetHours(e.target.value)}
                className="w-full rounded-xl border border-[#dce6f7] bg-[#f8fbff] px-3 py-2 text-xs text-[#0b1b3b]"
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block font-semibold text-[#243656]">Session Length (min)</span>
              <input
                type="number"
                min={15}
                max={240}
                step={15}
                value={sessionMinutes}
                onChange={(e) => setSessionMinutes(e.target.value)}
                className="w-full rounded-xl border border-[#dce6f7] bg-[#f8fbff] px-3 py-2 text-xs text-[#0b1b3b]"
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block font-semibold text-[#243656]">Priority (1-5)</span>
              <input
                type="number"
                min={1}
                max={5}
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
                className="w-full rounded-xl border border-[#dce6f7] bg-[#f8fbff] px-3 py-2 text-xs text-[#0b1b3b]"
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block font-semibold text-[#243656]">Goal Automation Level</span>
              <select
                value={goalAutoLevel}
                onChange={(e) => setGoalAutoLevel(Number(e.target.value) as AutomationLevel)}
                className="w-full rounded-xl border border-[#dce6f7] bg-[#f8fbff] px-3 py-2 text-xs text-[#0b1b3b]"
              >
                <option value={0}>Level 0 — Suggest Only</option>
                <option value={1}>Level 1 — Confirm Every Change</option>
                <option value={2}>Level 2 — Limited Approved Automation</option>
              </select>
            </label>
          </div>
          <div className="mt-4 flex gap-2">
            <button type="submit" disabled={creating} className="inline-flex items-center gap-1.5 rounded-xl bg-[#2563eb] px-4 py-2 text-xs font-bold text-white hover:bg-[#1d4ed8] disabled:opacity-60">
              {creating ? <Loader2 className="size-3.5 animate-spin" /> : null}
              Create Goal
            </button>
            <button type="button" onClick={() => setShowCreate(false)} className="rounded-xl border border-[#dce6f7] px-4 py-2 text-xs text-[#243656]">
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      <GoalRecommendationsPanel
        pendingApprovals={pendingApprovals}
        recommendations={recommendations}
        notifications={notifications}
        actionHistory={actionHistory}
        busyGoalId={busyGoalId}
        onGoalAction={runGoalAction}
        onDismissNotification={markNotificationRead}
      />

      {/* Goals Filter & List */}
      <section aria-label="Scheduling goals" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-[#566a8f]">
            Scheduling Goals ({filteredGoals.length})
          </h3>
          <div className="flex flex-wrap gap-1.5">
            {STATUS_FILTERS.map((status) => (
              <button
                key={status}
                type="button"
                onClick={() => setStatusFilter(status)}
                className={cn(
                  "rounded-full border px-2.5 py-0.5 text-[10px] font-semibold transition-colors",
                  statusFilter === status
                    ? "border-blue-300 bg-[#eff6ff] text-[#2563eb]"
                    : "border-[#dce6f7] bg-[#f8fbff] text-[#566a8f] hover:text-[#0b1b3b]",
                )}
              >
                {status}
              </button>
            ))}
          </div>
        </div>

        {loading && !hasLoadedOnce ? (
          <div className="flex items-center justify-center rounded-2xl border border-[#dce6f7] bg-white p-8 text-xs text-[#566a8f]">
            <Loader2 className="mr-2 size-4 animate-spin text-[#2563eb]" /> Loading scheduling goals…
          </div>
        ) : filteredGoals.length === 0 ? (
          <div className="rounded-2xl border border-[#dce6f7] bg-white p-6 text-center text-xs text-[#566a8f]">
            No goals match this filter. Click &ldquo;New Goal&rdquo; or ask AURA in chat (e.g., &ldquo;Schedule 10 hours of ML revision this week&rdquo;).
          </div>
        ) : (
          <div className="space-y-3">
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
    </div>
  )
}
