"use client"

import {
  type ChangeEvent,
  type FormEvent,
  useEffect,
  useRef,
  useState,
} from "react"
import { AnimatePresence, motion } from "framer-motion"
import { Bug, ImagePlus, ShieldCheck, X } from "lucide-react"
import { toast } from "sonner"
import { useSession } from "next-auth/react"
import { toastError } from "@/lib/toast"
import { cn } from "@/lib/utils"

interface BugReportModalProps {
  open: boolean
  onClose: () => void
}

const BUG_CATEGORIES: { value: string; label: string }[] = [
  { value: "chat_ai", label: "Chat / AI" },
  { value: "timetable", label: "Timetable" },
  { value: "calendar", label: "Calendar" },
  { value: "login_auth", label: "Login / Auth" },
  { value: "performance", label: "Performance" },
  { value: "ui_ux", label: "UI / Design" },
  { value: "other", label: "Other" },
]

export function BugReportModal({ open, onClose }: BugReportModalProps) {
  return (
    <AnimatePresence>
      {open ? (
        <BugReportDialog key="bug-report-dialog" onClose={onClose} />
      ) : null}
    </AnimatePresence>
  )
}

function BugReportDialog({ onClose }: { onClose: () => void }) {
  const { data: session } = useSession()
  const [queryText, setQueryText] = useState("")
  const [category, setCategory] = useState("other")
  const [image, setImage] = useState<File | null>(null)
  const [preview, setPreview] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const closeButtonRef = useRef<HTMLButtonElement>(null)
  const screenshotsEnabled = (process.env.NEXT_PUBLIC_BUG_REPORT_SCREENSHOTS ?? (process.env.NODE_ENV === "production" ? "false" : "true")) === "true"
  const fileInputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose()
    }
    document.addEventListener("keydown", onKey)
    closeButtonRef.current?.focus()
    return () => document.removeEventListener("keydown", onKey)
  }, [onClose])

  useEffect(() => {
    return () => {
      if (preview) URL.revokeObjectURL(preview)
    }
  }, [preview])

  const handleImageChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0] ?? null
    if (!file) return

    if (file.size > 5 * 1024 * 1024) {
      toastError("Screenshot must be under 5 MB")
      e.target.value = ""
      return
    }
    setImage(file)
    if (preview) URL.revokeObjectURL(preview)
    setPreview(URL.createObjectURL(file))
  }

  const removeImage = () => {
    setImage(null)
    if (preview) {
      URL.revokeObjectURL(preview)
      setPreview(null)
    }
    if (fileInputRef.current) fileInputRef.current.value = ""
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!queryText.trim()) {
      toastError("Please describe the bug before submitting")
      return
    }

    setSubmitting(true)
    try {
      const fd = new FormData()
      fd.append("query_text", queryText.trim())
      fd.append("category", category)
      if (image) fd.append("image", image, image.name)

      const res = await fetch("/api/bug-report", { method: "POST", body: fd })
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { error?: string }
        throw new Error(body.error ?? "Submission failed")
      }

      toast.success("Bug reported — thanks! We'll look into it.")
      onClose()
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not submit report")
    } finally {
      setSubmitting(false)
    }
  }

  const role = session?.user?.role ?? "unknown"
  const displayRole = role
    .replace("faculty_", "Faculty – ")
    .replace("dean_", "Dean – ")
    .replace(/\b\w/g, (c) => c.toUpperCase())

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
        aria-label="Report a bug"
        className="relative max-h-[92dvh] w-full max-w-md overflow-y-auto rounded-t-3xl border border-[#E2E8F0] bg-white p-6 shadow-[0_24px_60px_-20px_rgba(23,37,84,0.28)] chat-v2-scroll sm:rounded-2xl"
        initial={{ scale: 0.97, opacity: 0, y: 20 }}
        animate={{ scale: 1, opacity: 1, y: 0 }}
        exit={{ scale: 0.97, opacity: 0, y: 20 }}
        transition={{ type: "spring", stiffness: 320, damping: 28 }}
      >
        <div className="mx-auto mb-4 h-1 w-10 rounded-full bg-[#CBD5E1] sm:hidden" aria-hidden="true" />
        <div className="mb-5 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex size-9 shrink-0 items-center justify-center rounded-xl bg-[#EFF6FF] text-[#2563EB] ring-1 ring-blue-200/80">
              <Bug className="size-4" />
            </span>
            <div>
              <h2 className="text-base font-bold tracking-tight text-[#172554]">Report a Bug</h2>
              <p className="text-xs text-[#64748B]">
                Tell us what broke and we&apos;ll investigate.
              </p>
            </div>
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

        <div className="mb-5 flex items-center justify-between gap-3 rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3.5 py-2.5">
          <div className="min-w-0">
            <div className="flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-[#2563EB]">
              <ShieldCheck className="size-3" /> Submitting as
            </div>
            <div className="truncate text-xs font-semibold text-[#172554]">{displayRole}</div>
            {session?.user?.email && (
              <div className="truncate text-[11px] text-[#64748B]">{session.user.email}</div>
            )}
          </div>
        </div>

        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <span className="text-xs font-semibold text-[#334155]">Category</span>
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Bug category">
              {BUG_CATEGORIES.map((c) => {
                const selected = category === c.value
                return (
                  <button
                    key={c.value}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => setCategory(c.value)}
                    className={cn(
                      "rounded-full px-3 py-1.5 text-xs font-medium transition-colors",
                      selected
                        ? "bg-[#2563EB] text-white shadow-2xs"
                        : "border border-[#E2E8F0] bg-[#F7F9FC] text-[#475569] hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]",
                    )}
                  >
                    {c.label}
                  </button>
                )
              })}
            </div>
          </div>

          <div className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between">
              <label htmlFor="bug-query" className="text-xs font-semibold text-[#334155]">
                Describe the bug <span className="text-[#DC2626]">*</span>
              </label>
              <span className="rounded-full bg-[#F1F5F9] px-2 py-0.5 text-[10px] font-medium text-[#64748B]">
                {queryText.length}/5000
              </span>
            </div>
            <textarea
              id="bug-query"
              rows={4}
              value={queryText}
              onChange={(e) => setQueryText(e.target.value)}
              placeholder="What went wrong? What were you doing when it happened?"
              maxLength={5000}
              required
              className="resize-none rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3 py-2.5 text-sm text-[#1E293B] outline-none transition-colors placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:bg-white focus:ring-2 focus:ring-blue-500/15"
            />
          </div>

          {screenshotsEnabled && (
            <div className="flex flex-col gap-1.5">
              <span className="text-xs font-semibold text-[#334155]">
                Screenshot <span className="font-normal text-[#64748B]">(optional)</span>
              </span>

              {preview ? (
                <div className="relative overflow-hidden rounded-xl border border-[#E2E8F0] bg-[#F7F9FC]">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={preview}
                    alt="Screenshot preview"
                    className="max-h-40 w-full object-contain"
                  />
                  <button
                    type="button"
                    onClick={removeImage}
                    aria-label="Remove screenshot"
                    className="absolute right-2 top-2 rounded-full bg-[#172554]/80 p-1 text-white transition-colors hover:bg-[#DC2626]"
                  >
                    <X className="size-4" />
                  </button>
                  <div className="border-t border-[#E2E8F0] px-3 py-1.5 text-[11px] text-[#64748B]">
                    {image?.name ?? "screenshot"}
                  </div>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  className={cn(
                    "flex h-24 w-full flex-col items-center justify-center gap-1 rounded-xl border border-dashed border-[#CBD5E1] bg-[#F7F9FC] text-sm text-[#64748B] transition-colors",
                    "hover:border-[#2563EB] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]",
                  )}
                >
                  <ImagePlus className="size-5" />
                  <span className="text-xs font-medium">Click to attach a screenshot</span>
                  <span className="text-[11px] text-[#94A3B8]">
                    PNG, JPG, WEBP, GIF — max 5 MB
                  </span>
                </button>
              )}

              <input
                ref={fileInputRef}
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                className="hidden"
                onChange={handleImageChange}
              />
            </div>
          )}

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
              disabled={submitting || !queryText.trim()}
              className="inline-flex items-center justify-center rounded-xl bg-gradient-to-b from-[#2563EB] to-[#1D4ED8] px-5 py-2.5 text-sm font-semibold text-white shadow-xs transition-all hover:brightness-105 active:scale-[0.99] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {submitting ? "Submitting…" : "Submit report"}
            </button>
          </div>
        </form>
      </motion.div>
    </motion.div>
  )
}
