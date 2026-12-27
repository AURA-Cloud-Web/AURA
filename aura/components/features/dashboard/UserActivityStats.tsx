"use client"

import React, { useState, useEffect } from "react"
import { Users, GraduationCap, BookOpen, AlertCircle, Clock } from "lucide-react"
import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer } from "recharts"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { getErrorMessage, toastError } from "@/lib/toast"

interface RoleCounts {
  student: number
  faculty: number
  admin: number
  total: number
}

interface UserStats {
  registered: RoleCounts
  recently_active: RoleCounts
  window_days: number
}

interface StatCardProps {
  label: string
  icon: React.ReactNode
  active: number
  registered: number
  windowDays: number
}

function StatCard({ label, icon, active, registered, windowDays }: StatCardProps) {
  return (
    <div className="rounded-xl bg-aura-surface-subtle border border-subtle-line p-4">
      <div className="flex items-center gap-1.5 text-xs text-aura-slate mb-1">
        {icon}
        {label}
      </div>
      <div className="flex items-baseline gap-2">
        <span className="text-2xl font-bold text-foreground">{active}</span>
        <span className="text-[10px] text-aura-slate">active in last {windowDays}d</span>
      </div>
      <div className="mt-2 text-[10px] text-aura-slate">
        of {registered} registered
      </div>
    </div>
  )
}

export function UserActivityStats() {
  const [stats, setStats] = useState<UserStats | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [days, setDays] = useState(7)

  useEffect(() => {
    async function fetchStats() {
      setLoading(true)
      setError(null)
      try {
        const res = await fetch(`/api/admin/stats/users?days=${days}`)
        if (!res.ok) {
          const errData = await res.json()
          throw new Error(errData.error || "Failed to fetch user stats")
        }
        const data = await res.json()
        setStats(data)
      } catch (err) {
        const msg = getErrorMessage(err, "Failed to load user activity data.")
        setError(msg)
        toastError(msg)
      } finally {
        setLoading(false)
      }
    }
    fetchStats()
  }, [days])

  const chartData = stats
    ? [
        {
          name: "Students",
          registered: stats.registered.student,
          active: stats.recently_active.student,
        },
        {
          name: "Faculty",
          registered: stats.registered.faculty,
          active: stats.recently_active.faculty,
        },
      ]
    : []

  return (
    <div className="mb-6 rounded-2xl border border-border bg-card p-5 animate-in fade-in slide-in-from-bottom-4 duration-500">
      <div className="flex items-center justify-between mb-6">
        <h2 className="text-lg font-semibold text-aura-navy-soft flex items-center gap-2 font-sans">
          <Users className="size-5 text-aura-cobalt" />
          User Activity
        </h2>
        <div className="flex items-center gap-2">
          <Clock className="size-4 text-aura-slate" />
          <select
            aria-label="User activity period"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="bg-aura-surface-muted border border-aura-border-strong text-xs text-aura-navy-soft rounded-lg px-2 py-1 outline-none focus:border-aura-cobalt"
          >
            <option value={1}>Last 24 Hours</option>
            <option value={7}>Last 7 Days</option>
            <option value={14}>Last 14 Days</option>
            <option value={30}>Last 30 Days</option>
            <option value={90}>Last 90 Days</option>
          </select>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-xl border border-red-200 bg-red-50/70 p-3 text-xs text-destructive mb-4">
          <AlertCircle className="size-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <CardsSkeleton label="Loading user activity…" className="grid grid-cols-1 gap-4 space-y-0 sm:grid-cols-3" cardClassName="h-28" />
      ) : stats ? (
        <div className="space-y-6">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            <StatCard
              label="Students"
              icon={<GraduationCap className="size-3.5 text-aura-cobalt" />}
              active={stats.recently_active.student}
              registered={stats.registered.student}
              windowDays={stats.window_days}
            />
            <StatCard
              label="Faculty"
              icon={<BookOpen className="size-3.5 text-aura-cobalt" />}
              active={stats.recently_active.faculty}
              registered={stats.registered.faculty}
              windowDays={stats.window_days}
            />
            <StatCard
              label="All Users"
              icon={<Users className="size-3.5 text-aura-cobalt" />}
              active={stats.recently_active.total}
              registered={stats.registered.total}
              windowDays={stats.window_days}
            />
          </div>

          <div className="h-65 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chartData} margin={{ top: 10, right: 20, bottom: 0, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                <XAxis dataKey="name" stroke="var(--input)" tick={{ fill: "var(--muted-foreground)", fontSize: 12 }} />
                <YAxis stroke="var(--input)" tick={{ fill: "var(--muted-foreground)", fontSize: 12 }} allowDecimals={false} width={40} />
                <Tooltip
                  itemStyle={{ color: "var(--popover-foreground)" }}
                  cursor={{ fill: "var(--muted)" }}
                  contentStyle={{
                    backgroundColor: "var(--popover)",
                    border: "1px solid var(--border)",
                    borderRadius: "8px",
                    fontSize: "12px",
                  }}
                />
                <Legend wrapperStyle={{ fontSize: "11px" }} />
                <Bar dataKey="registered" name="Registered" fill="var(--chart-2)" radius={[4, 4, 0, 0]} barSize={40} />
                <Bar dataKey="active" name={`Active (${stats.window_days}d)`} fill="var(--chart-1)" radius={[4, 4, 0, 0]} barSize={40} />
              </BarChart>
            </ResponsiveContainer>
          </div>

          <p className="text-center text-[10px] text-aura-slate font-sans">
            Activity is measured from personal-data queries in the audit log — users who only ask
            public questions are not counted as active.
          </p>
        </div>
      ) : null}
    </div>
  )
}
