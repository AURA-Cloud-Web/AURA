"use client"

import Link from "next/link"
import { useState } from "react"
import { ArrowLeft, MapPin, Search } from "lucide-react"

interface Session {
  day: number
  start: string
  end: string
  course: string
  kind: string
  detail: string
  room: string
  faculty: string
  cohorts: string[]
}

const weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
const kinds = ["Lecture", "Lab", "Tutorial"]
const control = "h-11 w-full min-w-0 rounded-xl border border-border bg-card px-3 text-sm text-aura-navy focus-visible:outline-2 focus-visible:outline-primary"

function normalize(text: string) {
  return text.toLowerCase().replace(/[^a-z0-9]/g, "")
}

export function CampusTimetable({ sessions }: { sessions: Session[] }) {
  const [search, setSearch] = useState("")
  const [day, setDay] = useState("")
  const [kind, setKind] = useState("")
  const [programme, setProgramme] = useState("")
  const terms = search.trim().split(/\s+/).map(normalize).filter(Boolean)
  const programmes = Array.from(new Set(sessions.flatMap(s => s.cohorts.map(c => c.split(" ")[0])))).sort()
  const matches = sessions.filter(s => {
    if (day && weekdays[s.day] !== day) return false
    if (kind && s.kind !== kind) return false
    if (programme && !s.cohorts.some(c => c.split(" ")[0] === programme)) return false
    const fields = [s.course, s.room, s.faculty, s.detail, ...s.cohorts]
    return terms.every(term => fields.some(value => term.length === 1
      ? value.toLowerCase().split(/[^a-z0-9]+/).includes(term)
      : normalize(value).includes(term),
    ))
  })
  const filtered = Boolean(search || day || kind || programme)

  return (
    <div className="space-y-5">
      <Link href="/dashboard" className="inline-flex items-center gap-2 text-sm font-medium text-aura-cobalt">
        <ArrowLeft className="size-4" /> Back to dashboard
      </Link>
      <section aria-label="Timetable filters" className="space-y-3 rounded-2xl border border-border bg-card p-4">
        <h2 className="font-semibold text-aura-navy">Winter 2026–27 · All campus classes</h2>
        <p className="text-sm text-aura-slate">
          Times are in IST. This shared schedule includes classes outside your personal timetable.
          Lectures listed as electives have their own programme filter.
        </p>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-[2fr_1fr_1fr_1fr]">
          <label className="relative col-span-full lg:col-span-1">
            <Search className="absolute left-3 top-3.5 size-4 text-aura-slate" aria-hidden />
            <input type="search" className={control + " pl-9"} aria-label="Search campus timetable"
              placeholder="Course, group, faculty or room" value={search} onChange={e => setSearch(e.target.value)} />
          </label>
          <select className={control} aria-label="Weekday" value={day} onChange={e => setDay(e.target.value)}>
            <option value="">All days</option>
            {weekdays.map(d => <option key={d}>{d}</option>)}
          </select>
          <select className={control} aria-label="Session type" value={kind} onChange={e => setKind(e.target.value)}>
            <option value="">All types</option>
            {kinds.map(k => <option key={k}>{k}</option>)}
          </select>
          <select className={control + " col-span-full sm:col-span-1"} aria-label="Programme" value={programme} onChange={e => setProgramme(e.target.value)}>
            <option value="">All programmes</option>
            {programmes.map(p => <option key={p}>{p}</option>)}
          </select>
        </div>
        <div className="flex items-center justify-between text-sm text-aura-slate">
          <span role="status">{matches.length} {matches.length === 1 ? "session" : "sessions"}</span>
          {filtered && <button type="button" className="p-1 font-semibold text-aura-cobalt" onClick={() => {
            setSearch("")
            setDay("")
            setProgramme("")
            setKind("")
          }}>Clear filters</button>}
        </div>
      </section>
      {!day && (
        <details className="rounded-xl border border-border bg-card px-4 py-3 text-sm text-aura-slate">
          <summary className="cursor-pointer font-medium text-aura-navy">Workbook notes · No fixed time</summary>
          <ul className="mt-3 list-disc space-y-2 pl-5">
            <li>EL415 lab · Free slot, MA/BBP. The workbook gives no fixed day, room or time.</li>
            <li>CC101 certificate course · All BTech Semester II programmes, Sanjay Srivastava (SS).</li>
            <li>CE0001 certificate course · BS-MS IT and DS &amp; AI Semester II, Sanjay Srivastava (SS).</li>
          </ul>
        </details>
      )}
      {!matches.length && <p className="text-sm text-aura-slate">No scheduled classes match these filters.</p>}
      {weekdays.map((name, index) => {
        const rows = matches.filter(s => s.day === index)
        if (!rows.length) return null
        return (
          <section key={name} aria-label={name}>
            <h2 className="mb-2 text-lg font-semibold text-aura-navy">{name}</h2>
            <ul className="divide-y divide-border rounded-2xl border border-border bg-card">
              {rows.map(s => (
                <li key={[s.start, s.end, s.course, s.kind, s.detail, s.room, s.faculty].join("|")}
                  className="grid gap-2 p-4 text-sm sm:grid-cols-[9rem_1fr_1fr] sm:items-center">
                  <div className="flex items-center justify-between sm:block">
                    <div className="font-semibold tabular-nums text-aura-navy">{s.start} – {s.end}</div>
                    <span className="text-xs font-semibold text-aura-cobalt">{s.kind}</span>
                  </div>
                  <div>
                    <strong className="text-aura-navy">{s.course}</strong>
                    {s.detail && <span className="ml-2 text-xs text-aura-slate">{s.detail}</span>}
                    <div className="mt-1 text-xs text-aura-slate">{s.cohorts.join(" · ")}</div>
                  </div>
                  <div>
                    <div className="flex items-center gap-1 font-medium text-aura-navy"><MapPin aria-hidden className="size-3.5" />{s.room}</div>
                    <div className="mt-1 text-xs text-aura-slate">{s.faculty}</div>
                  </div>
                </li>
              ))}
            </ul>
          </section>
        )
      })}
    </div>
  )
}
