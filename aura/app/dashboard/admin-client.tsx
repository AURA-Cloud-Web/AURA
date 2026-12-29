"use client"

import React, { useState } from "react"
import dynamic from "next/dynamic"
import {
  Search,
  Plus,
  Trash2,
  Shield,
  Calendar,
  Loader2,
  CheckCircle2,
  AlertCircle,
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
import { FieldError } from "@/components/ui/field-error"
import { DashboardTabs } from "@/components/features/dashboard/DashboardTabs"
import { FeatureSwitches } from "@/components/features/dashboard/FeatureSwitches"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { WorkspaceShell } from "@/components/ui/workspace-shell"

// Each tab's code loads when the tab is opened. The charts are the largest part of it.
const loading = () => <CardsSkeleton label="Loading…" cardClassName="h-40" />
const QueryTraceDashboard = dynamic(() => import("@/components/features/dashboard/QueryTraceDashboard").then(m => m.QueryTraceDashboard), { loading })
const BugReportsDashboard = dynamic(() => import("@/components/features/dashboard/BugReportsDashboard").then(m => m.BugReportsDashboard), { loading })
const PlatformKeysManager = dynamic(() => import("@/components/features/dashboard/PlatformKeysManager").then(m => m.PlatformKeysManager), { loading })
const UserActivityStats = dynamic(() => import("@/components/features/dashboard/UserActivityStats").then(m => m.UserActivityStats), { loading })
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
}

export default function AdminBindingsClient({ secondary = false }: AdminBindingsClientProps) {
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
    setErpId(searchQuery.trim())

    try {
      const res = await fetch(`/api/admin/users/${encodeURIComponent(searchQuery.trim())}/bindings`)
      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.error || "Failed to fetch bindings")
      }
      setBindings(data.bindings || [])
    } catch (err) {
      const msg = getErrorMessage(err, "Something went wrong.")
      setError(msg)
      toastError(msg)
      setBindings([])
    } finally {
      setLoading(false)
    }
  }

  const handleAddBinding = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!show({ binding: !newBinding.trim() ? "Enter a role or scope to grant." : undefined }) || !erpId) return

    setSubmitting(true)
    setError(null)
    setSuccess(null)

    try {
      const body = { binding: newBinding.trim(), expires_at: expiresAt || null }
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
      const successText = `Binding '${newBinding}' successfully added!`
      setSuccess(successText)
      toastSuccess(successText)
      setNewBinding("")
      setExpiresAt("")

      const refreshRes = await fetch(`/api/admin/users/${encodeURIComponent(erpId)}/bindings`)
      if (!refreshRes.ok) throw new Error("Failed to refresh bindings")
      const refreshData = await refreshRes.json()
      setBindings(refreshData.bindings || [])
    } catch (err) {
      const msg = getErrorMessage(err, "Something went wrong.")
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

      const successText = `Binding '${bindingName}' successfully revoked!`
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
        toastSuccess(`Binding '${bindingName}' restored`)
        await refresh()
      })
      await refresh()
    } catch (err) {
      const msg = getErrorMessage(err, "Something went wrong.")
      setError(msg)
      toastError(msg)
    } finally {
      setRevokingId(null)
    }
  }

  const tabs = [
    { id: "traces" as const, label: "Query Telemetry", shortLabel: "Queries", icon: Activity },
    { id: "access" as const, label: "Access & Role Bindings", shortLabel: "Access", icon: Shield },
    { id: "keys" as const, label: "Shared API Keys", shortLabel: "Keys", icon: KeyRound },
    { id: "features" as const, label: "Features", shortLabel: "Features", icon: ToggleRight },
    { id: "bugs" as const, label: "Bug Reports", shortLabel: "Bugs", icon: Bug },
    { id: "latency" as const, label: "System Latency", shortLabel: "Latency", icon: Clock },
  ]

  return (
    <WorkspaceShell
      section="dashboard"
      title="Admin Dashboard"
      subtitle="Operational telemetry, role bindings, shared API keys, bug triage, and system latency."
      badge="Admin"
      showCalendarSettings={false}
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

      {activeTab === "bugs" && <BugReportsDashboard />}

      {activeTab === "keys" && <PlatformKeysManager />}

      {activeTab === "features" && <FeatureSwitches />}

      {activeTab === "access" && (
        <div className="space-y-5">
          <UserActivityStats />
          <AdminAccessManager />

          <div className="rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)]">
            <form onSubmit={handleSearch} className="flex flex-col gap-2.5 sm:flex-row">
              <div className="relative flex-1">
                <Search className="absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-quiet" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search user by ERP ID (e.g. 202101001, FAC001)..."
                  className="w-full rounded-xl border border-border bg-aura-surface-subtle py-2.5 pl-10 pr-4 text-sm text-aura-navy-soft outline-none transition-colors placeholder:text-quiet focus:border-aura-cobalt focus:bg-card focus:ring-2 focus:ring-blue-500/15"
                />
              </div>
              <button
                type="submit"
                disabled={loading}
                className="flex items-center justify-center gap-2 rounded-xl bg-primary px-6 py-2.5 text-sm font-semibold text-primary-foreground shadow-xs transition-colors hover:bg-action-hover disabled:opacity-50"
              >
                {loading ? <Loader2 className="size-4 animate-spin" /> : "Lookup"}
              </button>
            </form>

            {error && (
              <div className="mt-4 flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-destructive">
                <AlertCircle className="size-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            {success && (
              <div className="mt-4 flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-600">
                <CheckCircle2 className="size-4 shrink-0" />
                <span>{success}</span>
              </div>
            )}
          </div>

          {erpId && !loading && (
            <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
              <div className="h-fit rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)] md:col-span-1">
                <h2 className="mb-4 flex items-center gap-1.5 text-sm font-bold text-aura-navy">
                  <Plus className="size-4 text-aura-cobalt" />
                  Grant Scope
                </h2>
                <form noValidate onChange={clearEdited} onSubmit={handleAddBinding} className="flex flex-col gap-4">
                  <div className="flex flex-col gap-1.5">
                    <label htmlFor={field("binding").id} className="text-[10px] font-bold uppercase tracking-wider text-quiet">
                      Binding String
                    </label>
                    <input
                      {...field("binding")}
                      type="text"
                      value={newBinding}
                      onChange={(e) => setNewBinding(e.target.value)}
                      placeholder="e.g. class_advisor:ICT:2024"
                      required
                      className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-aura-navy-soft outline-none placeholder:text-quiet focus:border-aura-cobalt focus:bg-card"
                    />
                    <FieldError {...fieldError("binding")} />
                    <span className="mt-0.5 text-[10px] leading-normal text-quiet">
                      Roles include faculty_convenor_ug, faculty_convenor_pg, dean_students, dean_faculty, dean_academic, registrar, admin_staff, superadmin, and exam_committee. Scoped bindings include faculty_coord, class_advisor, and course_instructor.
                    </span>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <label className="text-[10px] font-bold uppercase tracking-wider text-quiet">
                      Expiration Date
                    </label>
                    <input
                      type="datetime-local"
                      value={expiresAt}
                      onChange={(e) => setExpiresAt(e.target.value)}
                      className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-aura-navy-soft outline-none focus:border-aura-cobalt focus:bg-card"
                    />
                    <span className="text-[10px] leading-normal text-quiet">
                      Leave empty for permanent bindings.
                    </span>
                  </div>

                  <button
                    type="submit"
                    disabled={submitting}
                    className="mt-1 flex w-full items-center justify-center gap-2 rounded-xl bg-primary py-2 text-xs font-semibold text-primary-foreground transition-colors hover:bg-action-hover disabled:opacity-50"
                  >
                    {submitting ? <Loader2 className="size-3.5 animate-spin" /> : "Grant Binding"}
                  </button>
                </form>
              </div>

              <div className="rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)] md:col-span-2">
                <h2 className="mb-4 flex items-center gap-1.5 text-sm font-bold text-aura-navy">
                  <Shield className="size-4 text-aura-cobalt" />
                  Active Bindings (ERP: {erpId})
                </h2>

                {bindings.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-input bg-aura-surface-subtle py-10 text-center">
                    <p className="text-xs text-quiet">No active bindings found for this user.</p>
                  </div>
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
                          <div className="flex flex-wrap items-center gap-3 text-[11px] text-quiet">
                            <span>Granted: {formatDay(b.granted_at)}</span>
                            {b.expires_at && (
                              <span className="flex items-center gap-1 font-medium text-aura-cobalt-hover">
                                <Calendar className="size-3" />
                                Expires: {formatDay(b.expires_at)}
                              </span>
                            )}
                            {b.revoked && (
                              <span className="font-semibold text-destructive">Revoked</span>
                            )}
                          </div>
                        </div>
                        {!b.revoked && (
                          <button
                            type="button"
                            onClick={() => handleRevokeBinding(b)}
                            disabled={revokingId === b.id}
                            aria-label={`Revoke ${b.binding}`}
                            className="ml-4 shrink-0 rounded-lg p-2 text-quiet transition-colors hover:bg-red-50 hover:text-destructive disabled:opacity-50"
                          >
                            {revokingId === b.id ? (
                              <Loader2 className="size-4 animate-spin" />
                            ) : (
                              <Trash2 className="size-4" />
                            )}
                          </button>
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
