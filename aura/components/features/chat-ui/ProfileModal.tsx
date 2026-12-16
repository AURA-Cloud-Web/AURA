"use client"

import { type FormEvent, useState } from "react"
import { Dialog } from "@/components/ui/dialog"
import { ShieldCheck, SlidersHorizontal, X } from "lucide-react"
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
            <h2 className="text-lg font-bold tracking-tight text-aura-navy">Your Profile</h2>
            <p className="mt-0.5 text-xs text-quiet">
              Manage how AURA personalizes your academic experience.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded-lg p-1.5 text-quiet transition-colors hover:bg-muted hover:text-aura-navy"
          >
            <X className="size-5" />
          </button>
        </div>

        {session?.user && (
          <div className="mb-5 rounded-2xl border border-blue-200/80 bg-accent/60 p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-aura-cobalt-hover">
                <ShieldCheck className="size-3.5 text-aura-cobalt" />
                Verified Identity
              </span>
              <span className="rounded-full bg-card px-2 py-0.5 text-[10px] font-medium text-quiet ring-1 ring-border">
                Read-only
              </span>
            </div>
            <div className="grid grid-cols-2 gap-3.5">
              <div className={isGuestProfile ? "col-span-2" : ""}>
                <div className="mb-0.5 text-[11px] text-quiet">Role</div>
                <div className="text-sm font-semibold capitalize text-aura-navy">{session.user.role}</div>
              </div>
              {!isFacultyProfile && !isGuestProfile ? (
                <div>
                  <div className="mb-0.5 text-[11px] text-quiet">Department</div>
                  <div className="text-sm font-semibold text-aura-navy">{session.user.department || "N/A"}</div>
                </div>
              ) : null}
              {!isGuestProfile ? (
                <div className={isFacultyProfile ? "" : "col-span-2"}>
                  <div className="mb-0.5 text-[11px] text-quiet">ERP ID</div>
                  <div className="font-mono text-sm font-semibold text-aura-navy">{session.user.erpId}</div>
                </div>
              ) : null}
            </div>
          </div>
        )}

        <div className="mb-3 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-quiet">
          <SlidersHorizontal className="size-3.5 text-aura-cobalt" />
          Editable Preferences
        </div>

        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <Field
            id="name"
            label="Name"
            value={draft.name}
            onChange={(v) => setDraft((d) => ({ ...d, name: v }))}
          />
          {!isFacultyProfile ? (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Field
                id="program"
                label="Program"
                placeholder="B.Tech CSE"
                value={draft.program}
                onChange={(v) => setDraft((d) => ({ ...d, program: v }))}
                hint={session?.user ? "Auto-filled from ERP" : undefined}
              />
              <Field
                id="year"
                label="Year"
                placeholder="2nd year"
                value={draft.year}
                onChange={(v) => setDraft((d) => ({ ...d, year: v }))}
                hint={session?.user ? "Auto-filled from ERP" : undefined}
              />
            </div>
          ) : null}
          <Field
            id="interests"
            label="Interests"
            placeholder={isFacultyProfile ? "Research, teaching, mentoring" : "AI, robotics, design"}
            value={draft.interests}
            onChange={(v) => setDraft((d) => ({ ...d, interests: v }))}
          />
          <div className="mt-1 flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-border bg-card px-4 py-2.5 text-sm font-semibold text-aura-slate transition-colors hover:bg-aura-surface-subtle"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center justify-center rounded-xl bg-primary hover:bg-action-hover px-5 py-2.5 text-sm font-semibold text-primary-foreground shadow-xs transition-all hover:brightness-105 disabled:opacity-50"
            >
              {saving ? "Saving…" : "Save profile"}
            </button>
          </div>
        </form>
    </Dialog>
  )
}

interface FieldProps {
  id: string
  label: string
  value: string
  onChange: (v: string) => void
  placeholder?: string
  hint?: string
}

function Field({ id, label, value, onChange, placeholder, hint }: FieldProps) {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-xs font-semibold text-aura-navy-soft">
        {label}
      </label>
      <input
        id={id}
        type="text"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        className="rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-sm text-aura-navy-soft outline-none transition-colors placeholder:text-quiet focus:border-aura-cobalt focus:bg-card focus:ring-2 focus:ring-blue-500/15"
      />
      {hint && value ? (
        <span className="text-[11px] text-quiet">{hint}</span>
      ) : null}
    </div>
  )
}
