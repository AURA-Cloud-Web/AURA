"use client"

import React, { useState } from "react"
import dynamic from "next/dynamic"
import {
  Search,
  Trash2,
  Shield,
  Calendar,
  Loader2,
  Activity,
  Clock,
  Bug,
  KeyRound,
  ToggleRight,
} from "lucide-react"
import { cn } from "@/lib/utils"
import { formatDay } from "@/lib/format"
import { idempotencyHeader, idempotencyKey, settleIdempotencyKey } from "@/lib/api/idempotency"
import { getErrorMessage, toastError, toastSuccess, toastUndo } from "@/lib/toast"
import { useUrlTab } from "@/hooks/use-url-tab"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { ErrorNotice, SectionHeading } from "@/components/ui/aura-primitives"
import { inputClass, labelClass } from "@/components/ui/fields"
import { Button } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field-error"
import { DashboardTabs } from "@/components/features/dashboard/DashboardTabs"
import { FeatureSwitches } from "@/components/features/dashboard/FeatureSwitches"
import { CardsSkeleton } from "@/components/ui/skeleton"
import type { NavAccess } from "@/lib/workspace-nav"
import { localTimeToInstant } from "@/lib/local-time"
import { WorkspaceShell } from "@/components/ui/workspace-shell"

// Each tab's code loads when the tab is opened. The charts are the largest part of it.
const loading = () => <CardsSkeleton label="Loading…" cardClassName="h-40" />
const QueryTraceDashboard = dynamic(() => import("@/components/features/dashboard/QueryTraceDashboard").then(m => m.QueryTraceDashboard), { loading })
const BugReportsDashboard = dynamic(() => import("@/components/features/dashboard/BugReportsDashboard").then(m => m.BugReportsDashboard), { loading })
const PulseReportsPanel = dynamic(() => import("@/components/features/dashboard/PulseReportsPanel").then(m => m.PulseReportsPanel), { loading })
const PlatformKeysManager = dynamic(() => import("@/components/features/dashboard/PlatformKeysManager").then(m => m.PlatformKeysManager), { loading })
const UserActivityStats = dynamic(() => import("@/components/features/dashboard/UserActivityStats").then(m => m.UserActivityStats), { loading })
const TwoFactorReset = dynamic(() => import("@/components/features/dashboard/TwoFactorReset").then(m => m.TwoFactorReset), { loading })
const AdminAccessManager = dynamic(() => import("@/components/features/dashboard/AdminAccessManager").then(m => m.AdminAccessManager), { loading })
const AdminChangeLog = dynamic(() => import("@/components/features/dashboard/AdminChangeLog").then(m => m.AdminChangeLog), { loading })
const SystemLatencyPanel = dynamic(() => import("@/components/features/dashboard/SystemLatencyPanel").then(m => m.SystemLatencyPanel), { loading })

interface Binding {
  id: string
  binding: string
  granted_at: string
  expires_at: string | null
  revoked: boolean
}

interface AdminBindingsClientProps {
  /** Shown at /dashboard/admin, beside the person's own student or faculty dashboard. */
  secondary?: boolean
  /** The places in their navigation, so it stays the same as on their other pages. */
  access?: NavAccess
}

export default function AdminBindingsClient({ secondary = false, access }: AdminBindingsClientProps) {
  const [activeTab, setActiveTab] = useUrlTab(["traces", "access", "keys", "features", "bugs", "latency"] as const)
  const [erpId, setErpId] = useState("")
  const [searchQuery, setSearchQuery] = useState("")
  const [loading, setLoading] = useState(false)
  const [bindings, setBindings] = useState<Binding[]>([])
  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState<string | null>(null)

  const [newBinding, setNewBinding] = useState("")
  const { show, clearEdited, field, error: fieldError } = useFieldErrors<"binding">()
  const [expiresAt, setExpiresAt] = useState("")
  const [submitting, setSubmitting] = useState(false)
  const [revokingId, setRevokingId] = useState<string | null>(null)

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!searchQuery.trim()) return

    setLoading(true)
    setError(null)
    setSuccess(null)
    setErpId("")
    setBindings([])

    try {
      const res = await fetch(`/api/admin/users/${encodeURIComponent(searchQuery.trim())}/bindings`)
      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.error || "Failed to fetch bindings")
      }
      setErpId(searchQuery.trim())
      setBindings(data.bindings || [])
    } catch (err) {
      const msg = getErrorMessage(err, "That did not work. Try again.")
      setError(msg)
      toastError(msg)
      setBindings([])
    } finally {
      setLoading(false)
    }
  }

  const handleAddBinding = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!show({ binding: !newBinding.trim() ? "Enter a role." : undefined }) || !erpId) return

    setSubmitting(true)
    setError(null)
    setSuccess(null)

    try {
      const body = { binding: newBinding.trim(), expires_at: localTimeToInstant(expiresAt) }
      const key = idempotencyKey(`binding/${erpId}`, body)
      const res = await fetch(`/api/admin/users/${encodeURIComponent(erpId)}/bindings`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...idempotencyHeader(key) },
        body: JSON.stringify(body),
      })

      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.error || "Failed to add binding")
      }

      settleIdempotencyKey(key)
      const successText = `Added ${newBinding}`
      setSuccess(successText)
      toastSuccess(successText)
      setNewBinding("")
      setExpiresAt("")

      const refreshRes = await fetch(`/api/admin/users/${encodeURIComponent(erpId)}/bindings`)
      if (!refreshRes.ok) throw new Error("Failed to refresh bindings")
      const refreshData = await refreshRes.json()
      setBindings(refreshData.bindings || [])
    } catch (err) {
      const msg = getErrorMessage(err, "That did not work. Try again.")
      setError(msg)
      toastError(msg)
    } finally {
      setSubmitting(false)
    }
  }

  const handleRevokeBinding = async ({ id: bindingId, binding: bindingName, expires_at }: Binding) => {
    setError(null)
    setSuccess(null)
    setRevokingId(bindingId)

    try {
      const res = await fetch(`/api/admin/bindings/${encodeURIComponent(bindingId)}`, {
        method: "DELETE",
      })

      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.error || "Failed to revoke binding")
      }

      const successText = `Removed ${bindingName}`
      setSuccess(successText)
      const bindingsUrl = `/api/admin/users/${encodeURIComponent(erpId)}/bindings`
      const refresh = async () => {
        const refreshRes = await fetch(bindingsUrl)
        if (!refreshRes.ok) throw new Error("Failed to refresh bindings")
        const refreshData = await refreshRes.json()
        // Revoked rows stay listed, so a list without this one is of someone looked up since.
        setBindings((shown) => shown.some((b) => b.id === bindingId) ? refreshData.bindings || [] : shown)
      }
      // The old row stays on record as revoked; undo grants the same scope again.
      toastUndo(successText, async () => {
        const restored = await fetch(bindingsUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ binding: bindingName, expires_at }),
        })
        if (!restored.ok) throw new Error("Failed to restore binding")
        setSuccess(null)
        toastSuccess(`Restored ${bindingName}`)
        await refresh()
      })
      await refresh()
    } catch (err) {
      const msg = getErrorMessage(err, "That did not work. Try again.")
      setError(msg)
      toastError(msg)
    } finally {
      setRevokingId(null)
    }
  }

  const tabs = [
    { id: "traces" as const, label: "Questions", shortLabel: "Questions", icon: Activity },
    { id: "access" as const, label: "People and roles", shortLabel: "People", icon: Shield },
    { id: "keys" as const, label: "Shared API keys", shortLabel: "Keys", icon: KeyRound },
    { id: "features" as const, label: "Features", shortLabel: "Features", icon: ToggleRight },
    { id: "bugs" as const, label: "Bug reports", shortLabel: "Bugs", icon: Bug },
    { id: "latency" as const, label: "Speed", shortLabel: "Speed", icon: Clock },
  ]

  return (
    <WorkspaceShell
      section="dashboard"
      title="Admin"
      subtitle="Questions, people, keys, features, bugs and speed."
      showCalendarSettings={access?.showCalendarSettings ?? false}
      showPulse={access?.showPulse}
      activeHref={secondary ? "/dashboard/admin" : undefined}
      showAdminLink={secondary}
      subNav={
        <DashboardTabs
          label="Admin sections"
          tabs={tabs}
          active={activeTab}
          onSelect={setActiveTab}
        />
      }
    >
      {activeTab === "traces" && <QueryTraceDashboard />}

      {activeTab === "bugs" && (
        <div className="space-y-5">
          <PulseReportsPanel />
          <BugReportsDashboard />
        </div>
      )}

      {activeTab === "keys" && <PlatformKeysManager />}

      {activeTab === "features" && <FeatureSwitches />}

      {activeTab === "access" && (
        <div className="space-y-5">
          <UserActivityStats />
          <AdminAccessManager />
          <TwoFactorReset />

          <div className="rounded-2xl border border-border bg-card p-5">
            <SectionHeading title="Roles of one person" subtitle="Look someone up to see, add or remove their roles." className="mb-4" />
            <form onSubmit={handleSearch} className="flex flex-col gap-2 sm:flex-row">
              <div className="relative flex-1">
                <Search aria-hidden="true" className="absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-quiet" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="202101001 or FAC001"
                  aria-label="ERP ID"
                  className={`${inputClass} pl-10`}
                />
              </div>
              <Button
                type="submit"
                disabled={loading}

              >
                {loading ? <Loader2 className="size-4 animate-spin" /> : "Look up"}
              </Button>
            </form>

            {error && (
              <ErrorNotice className="mt-4">{error}</ErrorNotice>
            )}

            {success && (
              <p role="status" className="mt-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700">{success}</p>
            )}
          </div>

          {erpId && !loading && (
            <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
              <div className="h-fit rounded-2xl border border-border bg-card p-5 md:col-span-1">
                <SectionHeading title="Add a role" className="mb-4" />
                <form noValidate onChange={clearEdited} onSubmit={handleAddBinding} className="flex flex-col gap-4">
                  <div className="flex flex-col gap-1.5">
                    <label htmlFor={field("binding").id} className={labelClass}>
                      Role
                    </label>
                    <input
                      {...field("binding")}
                      type="text"
                      value={newBinding}
                      onChange={(e) => setNewBinding(e.target.value)}
                      placeholder="class_advisor:ICT:2024"
                      required
                      className={inputClass}
                    />
                    <FieldError {...fieldError("binding")} />
                    <span className="mt-0.5 text-2xs leading-normal text-quiet">
                      For everyone: faculty_convenor_ug, faculty_convenor_pg, dean_students, dean_faculty, dean_academic, registrar, admin_staff, superadmin or exam_committee. With a scope: faculty_coord, class_advisor or course_instructor.
                    </span>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <label htmlFor="role-expires" className={labelClass}>
                      Ends on (optional)
                    </label>
                    <input
                      id="role-expires"
                      type="datetime-local"
                      value={expiresAt}
                      onChange={(e) => setExpiresAt(e.target.value)}
                      className={inputClass}
                    />
                  </div>

                  <Button className="mt-1 w-full"
                    type="submit"
                    disabled={submitting}

                  >
                    {submitting ? <Loader2 className="size-3.5 animate-spin" /> : "Add role"}
                  </Button>
                </form>
              </div>

              <div className="rounded-2xl border border-border bg-card p-5 md:col-span-2">
                <SectionHeading title={`Roles of ${erpId}`} className="mb-4" />

                {bindings.length === 0 ? (
                  <p className="rounded-xl bg-muted px-4 py-6 text-center text-sm text-aura-slate">No roles yet.</p>
                ) : (
                  <div className="space-y-2.5">
                    {bindings.map((b) => (
                      <div
                        key={b.id}
                        className={cn(
                          "flex items-center justify-between rounded-xl border px-4 py-3",
                          b.revoked
                            ? "border-red-100 bg-red-50/40 opacity-60"
                            : "border-border bg-aura-surface-subtle",
                        )}
                      >
                        <div className="flex min-w-0 flex-1 flex-col gap-1">
                          <span className="truncate font-mono text-xs font-semibold text-aura-navy">
                            {b.binding}
                          </span>
                          <div className="flex flex-wrap items-center gap-3 text-2xs text-quiet">
                            <span>Added {formatDay(b.granted_at)}</span>
                            {b.expires_at && (
                              <span className="flex items-center gap-1 font-medium text-aura-cobalt-hover">
                                <Calendar className="size-3" />
                                Ends {formatDay(b.expires_at)}
                              </span>
                            )}
                            {b.revoked && (
                              <span className="font-semibold text-destructive">Revoked</span>
                            )}
                          </div>
                        </div>
                        {!b.revoked && (
                          <Button variant="ghost" size="icon" className="ml-4 hover:text-destructive"
                            onClick={() => handleRevokeBinding(b)}
                            disabled={revokingId === b.id}
                            aria-label={`Remove ${b.binding}`}

                          >
                            {revokingId === b.id ? (
                              <Loader2 className="size-4 animate-spin" />
                            ) : (
                              <Trash2 className="size-4" />
                            )}
                          </Button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          <AdminChangeLog />
        </div>
      )}

      {activeTab === "latency" && <SystemLatencyPanel />}
    </WorkspaceShell>
  )
}
