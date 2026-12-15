"use client"

import { type FormEvent, useState, useEffect, useRef } from "react"
import { AnimatePresence, motion } from "framer-motion"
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
    <AnimatePresence>
      {open ? (
        <ProfileModalDialog
          key="profile-dialog"
          onClose={onClose}
          profile={profile}
          onSave={onSave}
        />
      ) : null}
    </AnimatePresence>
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
  const closeButtonRef = useRef<HTMLButtonElement>(null)
  const role: string = session?.user?.role ?? ""
  const isGuestProfile = role === "guest"
  const isFacultyProfile =
    role.startsWith("faculty") ||
    role.startsWith("dean") ||
    role === "registrar"

  useEffect(() => {
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose()
    }
    document.addEventListener("keydown", handleEscape)
    closeButtonRef.current?.focus()
    return () => document.removeEventListener("keydown", handleEscape)
  }, [onClose])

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
    <motion.div
      className="fixed inset-0 z-50 flex items-end justify-center p-0 sm:items-center sm:p-4"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
    >
      <div
        className="absolute inset-0 bg-[#172554]/35 backdrop-blur-xs"
        onClick={onClose}
        aria-hidden="true"
      />
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-label="Edit profile"
        className="relative max-h-[92dvh] w-full max-w-md overflow-y-auto rounded-t-3xl border border-[#E2E8F0] bg-white p-6 shadow-[0_24px_60px_-20px_rgba(23,37,84,0.28)] chat-v2-scroll sm:rounded-2xl"
        initial={{ scale: 0.97, opacity: 0, y: 20 }}
        animate={{ scale: 1, opacity: 1, y: 0 }}
        exit={{ scale: 0.97, opacity: 0, y: 20 }}
        transition={{ type: "spring", stiffness: 320, damping: 28 }}
      >
        <div className="mx-auto mb-4 h-1 w-10 rounded-full bg-[#CBD5E1] sm:hidden" aria-hidden="true" />
        <div className="mb-5 flex items-center justify-between">
          <div>
            <h2 className="text-lg font-bold tracking-tight text-[#172554]">Your Profile</h2>
            <p className="mt-0.5 text-xs text-[#64748B]">
              Manage how AURA personalizes your academic experience.
            </p>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded-lg p-1.5 text-[#64748B] transition-colors hover:bg-[#F1F5F9] hover:text-[#172554]"
          >
            <X className="size-5" />
          </button>
        </div>

        {session?.user && (
          <div className="mb-5 rounded-2xl border border-blue-200/80 bg-[#EFF6FF]/60 p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#1D4ED8]">
                <ShieldCheck className="size-3.5 text-[#2563EB]" />
                Verified Identity
              </span>
              <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-medium text-[#64748B] ring-1 ring-[#E2E8F0]">
                Read-only
              </span>
            </div>
            <div className="grid grid-cols-2 gap-3.5">
              <div className={isGuestProfile ? "col-span-2" : ""}>
                <div className="mb-0.5 text-[11px] text-[#64748B]">Role</div>
                <div className="text-sm font-semibold capitalize text-[#172554]">{session.user.role}</div>
              </div>
              {!isFacultyProfile && !isGuestProfile ? (
                <div>
                  <div className="mb-0.5 text-[11px] text-[#64748B]">Department</div>
                  <div className="text-sm font-semibold text-[#172554]">{session.user.department || "N/A"}</div>
                </div>
              ) : null}
              {!isGuestProfile ? (
                <div className={isFacultyProfile ? "" : "col-span-2"}>
                  <div className="mb-0.5 text-[11px] text-[#64748B]">ERP ID</div>
                  <div className="font-mono text-sm font-semibold text-[#172554]">{session.user.erpId}</div>
                </div>
              ) : null}
            </div>
          </div>
        )}

        <div className="mb-3 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#64748B]">
          <SlidersHorizontal className="size-3.5 text-[#2563EB]" />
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
              className="rounded-xl border border-[#E2E8F0] bg-white px-4 py-2.5 text-sm font-semibold text-[#475569] transition-colors hover:bg-[#F7F9FC]"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center justify-center rounded-xl bg-gradient-to-b from-[#2563EB] to-[#1D4ED8] px-5 py-2.5 text-sm font-semibold text-white shadow-xs transition-all hover:brightness-105 disabled:opacity-50"
            >
              {saving ? "Saving…" : "Save profile"}
            </button>
          </div>
        </form>
      </motion.div>
    </motion.div>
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
      <label htmlFor={id} className="text-xs font-semibold text-[#334155]">
        {label}
      </label>
      <input
        id={id}
        type="text"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        className="rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3 py-2 text-sm text-[#1E293B] outline-none transition-colors placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:bg-white focus:ring-2 focus:ring-blue-500/15"
      />
      {hint && value ? (
        <span className="text-[11px] text-[#64748B]">{hint}</span>
      ) : null}
    </div>
  )
}
