"use client"

import { type FormEvent, useState } from "react"
import { humanize } from "@/lib/labels"
import { inputClass, labelClass } from "@/components/ui/fields"
import { Button } from "@/components/ui/button"
import { Dialog } from "@/components/ui/dialog"
import { X } from "lucide-react"
import { toast } from "sonner"
import type { StudentProfile } from "@/lib/chat-types"
import { useSession } from "next-auth/react"
import { toastError } from "@/lib/toast"

interface ProfileModalProps {
  open: boolean
  onClose: () => void
  profile: StudentProfile
  onSave: (profile: StudentProfile) => Promise<void>
}

export function ProfileModal({ open, onClose, profile, onSave }: ProfileModalProps) {
  return (
    <>
      {open ? (
        <ProfileModalDialog
          key="profile-dialog"
          onClose={onClose}
          profile={profile}
          onSave={onSave}
        />
      ) : null}
    </>
  )
}

interface ProfileModalDialogProps {
  onClose: () => void
  profile: StudentProfile
  onSave: (profile: StudentProfile) => Promise<void>
}

function ProfileModalDialog({ onClose, profile, onSave }: ProfileModalDialogProps) {
  const [draft, setDraft] = useState<StudentProfile>(profile)
  const [saving, setSaving] = useState(false)
  const { data: session } = useSession()
  const role: string = session?.user?.role ?? ""
  const isGuestProfile = role === "guest"
  const isFacultyProfile =
    role.startsWith("faculty") ||
    role.startsWith("dean") ||
    role === "registrar"

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    setSaving(true)
    try {
      await onSave(draft)
      toast.success("Profile saved")
      onClose()
    } catch {
      toastError("Could not save profile")
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog label="Edit profile" onClose={onClose}
      className="mx-auto mb-0 mt-auto max-h-[92dvh] w-full max-w-md overflow-y-auto rounded-t-3xl p-6 shadow-xl sm:my-auto sm:rounded-2xl">
        <div className="mx-auto mb-4 h-1 w-10 rounded-full bg-input sm:hidden" aria-hidden="true" />
        <div className="mb-5 flex items-center justify-between">
          <div>
            <h2 className="text-lg font-semibold tracking-tight text-foreground">Your profile</h2>
            <p className="mt-0.5 text-sm text-quiet">AURA uses this to fit its answers to you.</p>
          </div>
          <Button variant="ghost" size="icon"
            onClick={onClose}
            aria-label="Close"

          >
            <X className="size-5" />
          </Button>
        </div>

        {session?.user && (
          <dl className="mb-5 grid grid-cols-2 gap-x-4 gap-y-3 rounded-xl bg-muted px-4 py-3.5 text-sm">
            {([
              ["Role", humanize(session.user.role)],
              ["Department", !isFacultyProfile && !isGuestProfile && (session.user.department || "Not known")],
              ["ERP ID", !isGuestProfile && session.user.erpId],
            ] as const).filter(([, value]) => value).map(([name, value]) => (
              <div key={name}>
                <dt className="text-xs text-quiet">{name}</dt>
                <dd className="font-medium text-foreground">{value}</dd>
              </div>
            ))}
          </dl>
        )}

        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <Field
            id="name"
            label="Name"
            value={draft.name} maxLength={200}
            onChange={(v) => setDraft((d) => ({ ...d, name: v }))}
          />
          {!isFacultyProfile ? (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Field
                id="program"
                label="Program"
                placeholder="B.Tech CSE"
                value={draft.program} maxLength={200}
                onChange={(v) => setDraft((d) => ({ ...d, program: v }))}
                hint={session?.user ? "Filled in from your college record" : undefined}
              />
              <Field
                id="year"
                label="Year"
                placeholder="2nd year"
                value={draft.year} maxLength={50}
                onChange={(v) => setDraft((d) => ({ ...d, year: v }))}
                hint={session?.user ? "Filled in from your college record" : undefined}
              />
            </div>
          ) : null}
          <Field
            id="interests"
            label="Interests"
            placeholder={isFacultyProfile ? "Research, teaching, mentoring" : "AI, robotics, design"}
            value={draft.interests} maxLength={1000}
            onChange={(v) => setDraft((d) => ({ ...d, interests: v }))}
          />
          <div className="mt-1 flex items-center justify-end gap-2">
            <Button variant="outline"
              onClick={onClose}

            >
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={saving}

            >
              {saving ? "Saving…" : "Save profile"}
            </Button>
          </div>
        </form>
    </Dialog>
  )
}

interface FieldProps {
  maxLength: number
  id: string
  label: string
  value: string
  onChange: (v: string) => void
  placeholder?: string
  hint?: string
}

function Field({ maxLength, id, label, value, onChange, placeholder, hint }: FieldProps) {
  return (
    <div>
      <label htmlFor={id} className={labelClass}>
        {label}
      </label>
      <input
        id={id}
        maxLength={maxLength}
        type="text"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        className={inputClass}
      />
      {hint && value ? (
        <span className="mt-1 block text-xs text-quiet">{hint}</span>
      ) : null}
    </div>
  )
}
