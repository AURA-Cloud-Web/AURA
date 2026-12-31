"use client"

import React, { useState, useEffect } from "react"
import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer } from "recharts"
import { ErrorNotice, SectionHeading, Stats, SurfaceCard } from "@/components/ui/aura-primitives"
import { inputClass } from "@/components/ui/fields"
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

export function UserActivityStats() {
  const [stats, setStats] = useState<UserStats | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [days, setDays] = useState(7)

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    setStats(null)
    async function fetchStats() {
      setLoading(true)
      setError(null)
      try {
        const res = await fetch(`/api/admin/stats/users?days=${days}`, { signal })
        if (!res.ok) {
          const errData = await res.json()
          throw new Error(errData.error || "Failed to fetch user stats")
        }
        const data = await res.json()
        if (!signal.aborted) setStats(data)
      } catch (err) {
        if (signal.aborted) return
        const msg = getErrorMessage(err, "Failed to load user activity data.")
        setError(msg)
        toastError(msg)
      } finally {
        if (!signal.aborted) setLoading(false)
      }
    }
    fetchStats()
    return () => controller.abort()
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
    <SurfaceCard>
      <SectionHeading
        title="Who uses AURA"
        subtitle="Counts people who asked about their own data. Public questions are not counted."
        className="mb-5"
        action={
          <select aria-label="User activity period" value={days} onChange={(e) => setDays(Number(e.target.value))} className={inputClass}>
            <option value={1}>Last 24 hours</option>
            <option value={7}>Last 7 days</option>
            <option value={14}>Last 14 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </select>
        }
      />

      {error && <ErrorNotice className="mb-4">{error}</ErrorNotice>}

      {loading ? (
        <CardsSkeleton label="Loading user activity…" className="grid grid-cols-1 gap-4 space-y-0 sm:grid-cols-3" cardClassName="h-28" />
      ) : stats ? (
        <div className="space-y-6">
          <Stats
            items={([["Students", "student"], ["Faculty", "faculty"], ["Everyone", "total"]] as const).map(([label, role]) => ({
              label,
              value: stats.recently_active[role],
              note: `active, of ${stats.registered[role]} registered`,
            }))}
          />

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
                <Bar dataKey="active" name={`Active in ${stats.window_days} days`} fill="var(--chart-1)" radius={[4, 4, 0, 0]} barSize={40} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      ) : null}
    </SurfaceCard>
  )
}
