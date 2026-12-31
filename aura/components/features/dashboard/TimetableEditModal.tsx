"use client"

import { useEffect, useId, useState } from "react"
import { Loader2, Trash2, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog } from "@/components/ui/dialog"
import { FieldError } from "@/components/ui/field-error"
import { inputClass, labelClass } from "@/components/ui/fields"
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
  defaultSession?: TimetableSlot["session_type"]
  onClose: () => void
  /** Called after a successful save/remove so the parent can refetch the timetable. */
  onSaved: () => void
  /** Called when a change is taken back, by which time this dialog is gone. */
  onUndone: () => void
}

export function TimetableEditModal({
  mode,
  slot,
  defaultDay,
  defaultStart,
  defaultEnd,
  defaultSession,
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
    slot?.session_type ?? defaultSession ?? "lecture"
  )
  const [room, setRoom] = useState(slot?.room ?? "")
  const [facultyName, setFacultyName] = useState(slot?.faculty_name ?? "")
  const [note, setNote] = useState("")
  const values = JSON.stringify([day, startTime, endTime, courseCode, courseName, sessionType, room, facultyName, note])
  const [original] = useState(values)
  const dirty = original !== values

  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = true
    }
    window.addEventListener("beforeunload", warn)
    return () => window.removeEventListener("beforeunload", warn)
  }, [dirty])

  const requestClose = () => {
    if (!saving && (!dirty || window.confirm("Discard your unsaved class changes?"))) onClose()
  }
  const id = useId()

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
        replaces: mode === "edit" ? slot?.master_id ?? undefined : undefined,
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
    <Dialog
      label={mode === "add" ? "Add a class" : "Edit class"}
      onClose={requestClose}
      className="mx-auto mb-0 mt-auto max-h-[90dvh] w-full max-w-full overflow-y-auto rounded-t-2xl border border-border p-5 sm:my-auto sm:max-w-md sm:rounded-2xl"
    >
      <div className="mb-4 flex items-center justify-between">
        <h3 className="text-lg font-semibold tracking-tight text-foreground">
          {mode === "add" ? "Add a class" : "Edit class"}
        </h3>
        <Button variant="ghost" size="icon" onClick={requestClose} disabled={saving} aria-label="Close" className="-mr-2">
          <X aria-hidden="true" />
        </Button>
      </div>

      {error && (
        <p role="alert" className="mb-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-destructive">
          {error}
        </p>
      )}

      {isLockedOverride ? (
        <div className="space-y-4">
          <p className="text-sm leading-relaxed text-aura-slate">
            You have already changed this class. To change it again, remove your change first, then add
            the class the way you want it.
          </p>
          <div className="rounded-xl border border-border bg-muted px-3 py-2.5 text-xs">
            <p className="font-semibold text-foreground">
              {courseName}
              {courseCode ? ` (${courseCode})` : ""}
            </p>
            <p className="mt-1 text-aura-slate">
              {day}, {startTime} to {endTime}
            </p>
          </div>
          <Button variant="destructive" onClick={() => void handleRemove()} disabled={saving} className="w-full border-red-200">
            {saving ? <Loader2 className="animate-spin" /> : <Trash2 aria-hidden="true" />}
            Remove this change
          </Button>
        </div>
      ) : (
        <div className="space-y-3" onChange={clearEdited}>
          <div>
            <label htmlFor={`${id}-day`} className={labelClass}>Day</label>
            {mode === "edit" ? (
              <p id={`${id}-day`} className="text-sm text-foreground">{day}</p>
            ) : (
              <select
                id={`${id}-day`}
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
                aria-describedby={mode === "edit" ? `${id}-start-help` : undefined}
                onChange={(e) => { setStartTime(e.target.value); clear("end") }}
                className={`${inputClass} ${mode === "edit" ? "opacity-60 cursor-not-allowed" : ""}`}
              />
              {mode === "edit" && (
                <p id={`${id}-start-help`} className="mt-1 text-xs text-quiet">
                  The start time identifies the original class. To move it, remove it and add a new class.
                </p>
              )}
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
              placeholder="Data Communication"
              className={inputClass}
            />
            <FieldError {...fieldError("course")} />
          </div>

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label htmlFor={`${id}-code`} className={labelClass}>Course code</label>
              <input
                id={`${id}-code`}
                type="text"
                value={courseCode}
                onChange={(e) => setCourseCode(e.target.value)}
                placeholder="CT303"
                className={inputClass}
              />
            </div>
            <div>
              <label htmlFor={`${id}-type`} className={labelClass}>Type</label>
              <select
                id={`${id}-type`}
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
              <label htmlFor={`${id}-room`} className={labelClass}>Room</label>
              <input
                id={`${id}-room`}
                type="text"
                value={room}
                onChange={(e) => setRoom(e.target.value)}
                placeholder="LT-2"
                className={inputClass}
              />
            </div>
            <div>
              <label htmlFor={`${id}-faculty`} className={labelClass}>Faculty</label>
              <input
                id={`${id}-faculty`}
                type="text"
                value={facultyName}
                onChange={(e) => setFacultyName(e.target.value)}
                placeholder="SS"
                className={inputClass}
              />
            </div>
          </div>

          <div>
            <label htmlFor={`${id}-note`} className={labelClass}>Note (optional)</label>
            <input
              id={`${id}-note`}
              type="text"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Only you see this"
              className={inputClass}
            />
          </div>

          <div className="flex gap-2 pt-1">
            {mode === "edit" && (
              <Button
                variant="destructive"
                onClick={() => {
                  clearError()
                  void handleRemove()
                }}
                disabled={saving}
              >
                <Trash2 aria-hidden="true" /> Remove
              </Button>
            )}
            <Button onClick={() => void handleSave()} disabled={saving} className="flex-1">
              {saving && <Loader2 className="animate-spin" />}
              {mode === "add" ? "Add class" : "Save changes"}
            </Button>
          </div>
        </div>
      )}
    </Dialog>
  )
}
