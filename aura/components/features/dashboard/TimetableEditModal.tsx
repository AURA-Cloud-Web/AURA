"use client"

import { useState } from "react"
import { Loader2, Trash2, X } from "lucide-react"
import { FieldError } from "@/components/ui/field-error"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { TimetableSlot } from "@/hooks/use-timetable"
import { useTimetableEditor } from "@/hooks/use-timetable-editor"
import { toastSuccess, toastUndo } from "@/lib/toast"

const DAY_OPTIONS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"] as const
const SESSION_TYPES = [
  { value: "lecture", label: "Lecture" },
  { value: "lab", label: "Lab" },
  { value: "tutorial", label: "Tutorial" },
] as const

interface TimetableEditModalProps {
  /** "add" for a brand-new entry, "edit" for an existing slot (custom override or plain master row). */
  mode: "add" | "edit"
  slot?: TimetableSlot
  /** Prefill for "add" mode, e.g. from the grid cell/row the person clicked. */
  defaultDay?: string
  defaultStart?: string
  defaultEnd?: string
  onClose: () => void
  /** Called after a successful save/remove so the parent can refetch the timetable. */
  onSaved: () => void
  /** Called when a change is taken back, by which time this dialog is gone. */
  onUndone: () => void
}

const inputClass =
  "w-full rounded-lg border border-border bg-muted px-3 py-2 text-xs text-foreground outline-none focus:border-aura-cobalt/60"
const labelClass = "mb-1 block text-[10px] font-medium uppercase tracking-wide text-aura-slate"

export function TimetableEditModal({
  mode,
  slot,
  defaultDay,
  defaultStart,
  defaultEnd,
  onClose,
  onSaved,
  onUndone,
}: TimetableEditModalProps) {
  const { saving, error, applyChange, removeChange, restoreChange, clearError } = useTimetableEditor()
  const { show, clear, clearEdited, field, error: fieldError } = useFieldErrors<"start" | "end" | "course">()

  const [day, setDay] = useState(slot?.day ?? defaultDay ?? "Monday")
  const [startTime, setStartTime] = useState(slot?.start_time ?? defaultStart ?? "")
  const [endTime, setEndTime] = useState(slot?.end_time ?? defaultEnd ?? "")
  const [courseCode, setCourseCode] = useState(slot?.course_code ?? "")
  const [courseName, setCourseName] = useState(slot?.course_name ?? "")
  const [sessionType, setSessionType] = useState<"lecture" | "lab" | "tutorial">(
    slot?.session_type ?? "lecture"
  )
  const [room, setRoom] = useState(slot?.room ?? "")
  const [facultyName, setFacultyName] = useState(slot?.faculty_name ?? "")
  const [note, setNote] = useState("")

  // Once a class already has a personal override on it (is_custom), the
  // backend has no way to further "replace" it from here — replace always
  // looks the class up by its ORIGINAL master day/time/course, which the
  // override has already changed. The safe, honest action at that point is
  // to remove the override and start over, not to silently fail a save.
  const isLockedOverride = mode === "edit" && Boolean(slot?.is_custom)

  const offerUndo = (message: string, takeBack: () => Promise<unknown>) =>
    toastUndo(message, async () => {
      await takeBack()
      onUndone()
    })
  /** A backend from before undo doesn't name the change it made, so there is nothing to take back. */
  const confirmChange = (message: string, changeId?: string) =>
    changeId ? offerUndo(message, () => removeChange(changeId)) : toastSuccess(message)

  const handleSave = async () => {
    if (isLockedOverride || !show({
      start: !startTime ? "Pick a start time." : undefined,
      end: mode === "add" && !endTime ? "Pick an end time."
        : endTime && startTime && endTime <= startTime ? "End time must be after start time." : undefined,
      course: !courseName.trim() ? "Enter the course name." : undefined,
    })) return
    try {
      const { change_id } = await applyChange({
        kind: mode === "add" ? "add" : "replace",
        day,
        start_time: startTime,
        end_time: endTime || undefined,
        course_code: courseCode || undefined,
        course_name: courseName,
        session_type: sessionType,
        room: room || undefined,
        faculty_name: facultyName || undefined,
        note: note || undefined,
      })
      confirmChange(mode === "add" ? "Class added" : "Class updated", change_id)
      onSaved()
    } catch {
      // error is already surfaced via the hook's `error` state
    }
  }

  const handleRemove = async () => {
    if (!slot) return
    try {
      if (slot.is_custom) {
        // This slot only exists because of a previous override (an "add"
        // or "replace") — undo that override directly by its own id.
        await removeChange(slot.id)
        offerUndo("Change removed", () => restoreChange(slot.id))
      } else {
        // Plain master-schedule row: record a "remove" override so it
        // stops showing on this student's own timetable.
        const { change_id } = await applyChange({
          kind: "remove",
          day: slot.day,
          start_time: slot.start_time,
          course_code: slot.course_code || undefined,
        })
        confirmChange("Class removed from your timetable", change_id)
      }
      onSaved()
    } catch {
      // error is already surfaced via the hook's `error` state
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-overlay/30 p-0 sm:items-center sm:p-4"
      onClick={onClose}
    >
      <div
        className="max-h-[90vh] w-full overflow-y-auto rounded-t-2xl border border-border bg-card p-5 sm:max-w-md sm:rounded-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-foreground">
            {mode === "add" ? "Add a class" : "Edit class"}
          </h3>
          <button type="button" onClick={onClose} aria-label="Close" className="text-aura-slate hover:text-aura-navy-soft">
            <X className="size-4" />
          </button>
        </div>

        {error && (
          <p role="alert" className="mb-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-destructive">
            {error}
          </p>
        )}

        {isLockedOverride ? (
          <div className="space-y-4">
            <p className="text-xs leading-relaxed text-aura-slate">
              This class already has a personal change on it, so it can&apos;t be edited further from here —
              remove the change first, then add it again the way you&apos;d like.
            </p>
            <div className="rounded-xl border border-border bg-muted px-3 py-2.5 text-xs">
              <p className="font-semibold text-foreground">
                {courseName}
                {courseCode ? ` (${courseCode})` : ""}
              </p>
              <p className="mt-1 text-aura-slate">
                {day} • {startTime}–{endTime}
              </p>
            </div>
            <button
              type="button"
              onClick={() => void handleRemove()}
              disabled={saving}
              className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-red-300 py-2.5 text-xs font-semibold text-destructive transition-colors hover:bg-red-50 disabled:opacity-40"
            >
              {saving ? <Loader2 className="size-3.5 animate-spin" /> : <Trash2 className="size-3.5" />}
              Remove this change
            </button>
          </div>
        ) : (
          <div className="space-y-3" onChange={clearEdited}>
            <div>
              <label className={labelClass}>Day</label>
              {mode === "edit" ? (
                <div className={inputClass}>
                  <span className="text-aura-slate">{day} (fixed — this identifies the class)</span>
                </div>
              ) : (
                <select
                  value={day}
                  onChange={(e) => setDay(e.target.value)}
                  className={inputClass}
                >
                  {DAY_OPTIONS.map((d) => (
                    <option key={d} value={d}>
                      {d}
                    </option>
                  ))}
                </select>
              )}
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label htmlFor={field("start").id} className={labelClass}>Start time</label>
                <input
                  {...field("start")}
                  type="time"
                  value={startTime}
                  disabled={mode === "edit"}
                  onChange={(e) => { setStartTime(e.target.value); clear("end") }}
                  className={`${inputClass} ${mode === "edit" ? "opacity-60 cursor-not-allowed" : ""}`}
                />
                <FieldError {...fieldError("start")} />
              </div>
              <div>
                <label htmlFor={field("end").id} className={labelClass}>End time</label>
                <input
                  {...field("end")}
                  type="time"
                  value={endTime}
                  onChange={(e) => setEndTime(e.target.value)}
                  className={inputClass}
                />
                <FieldError {...fieldError("end")} />
              </div>
            </div>

            <div>
              <label htmlFor={field("course").id} className={labelClass}>Course name</label>
              <input
                {...field("course")}
                type="text"
                value={courseName}
                onChange={(e) => setCourseName(e.target.value)}
                placeholder="e.g. Data Communication"
                className={inputClass}
              />
              <FieldError {...fieldError("course")} />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className={labelClass}>Course code</label>
                <input
                  type="text"
                  value={courseCode}
                  onChange={(e) => setCourseCode(e.target.value)}
                  placeholder="e.g. CT303"
                  className={inputClass}
                />
              </div>
              <div>
                <label className={labelClass}>Type</label>
                <select
                  value={sessionType}
                  onChange={(e) => setSessionType(e.target.value as typeof sessionType)}
                  className={inputClass}
                >
                  {SESSION_TYPES.map((t) => (
                    <option key={t.value} value={t.value}>
                      {t.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className={labelClass}>Room</label>
                <input
                  type="text"
                  value={room}
                  onChange={(e) => setRoom(e.target.value)}
                  placeholder="e.g. LT-2"
                  className={inputClass}
                />
              </div>
              <div>
                <label className={labelClass}>Faculty</label>
                <input
                  type="text"
                  value={facultyName}
                  onChange={(e) => setFacultyName(e.target.value)}
                  placeholder="e.g. SS"
                  className={inputClass}
                />
              </div>
            </div>

            <div>
              <label className={labelClass}>Note (optional)</label>
              <input
                type="text"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Why you're changing this — just for your own record"
                className={inputClass}
              />
            </div>

            <div className="flex gap-2 pt-1">
              {mode === "edit" && (
                <button
                  type="button"
                  onClick={() => {
                    clearError()
                    void handleRemove()
                  }}
                  disabled={saving}
                  className="flex items-center justify-center gap-1.5 rounded-xl border border-red-300 px-3 py-2.5 text-xs font-semibold text-destructive transition-colors hover:bg-red-50 disabled:opacity-40"
                >
                  <Trash2 className="size-3.5" /> Remove
                </button>
              )}
              <button
                type="button"
                onClick={() => void handleSave()}
                disabled={saving}
                className="flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-primary py-2.5 text-xs font-bold text-primary-foreground hover:bg-action-hover transition-opacity hover:opacity-90 disabled:opacity-40"
              >
                {saving && <Loader2 className="size-3.5 animate-spin" />}
                {mode === "add" ? "Add class" : "Save changes"}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
