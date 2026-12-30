"use client"

import {
  type ChangeEvent,
  type FormEvent,
  useEffect,
  useRef,
  useState,
} from "react"
import { flushSync } from "react-dom"
import { inputClass } from "@/components/ui/fields"
import { Button } from "@/components/ui/button"
import { Dialog } from "@/components/ui/dialog"
import { chatStorageScope } from "@/lib/auth/chat-storage"
import { draftKey, useFormDraft } from "@/lib/draft"
import { ImagePlus, X } from "lucide-react"
import { toast } from "sonner"
import { useSession } from "next-auth/react"
import { FieldError } from "@/components/ui/field-error"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { idempotencyHeader, idempotencyKey, settleIdempotencyKey } from "@/lib/api/idempotency"
import { toastError } from "@/lib/toast"
import { cn } from "@/lib/utils"

interface BugReportModalProps {
  open: boolean
  onClose: () => void
}

const BUG_CATEGORIES: { value: string; label: string }[] = [
  { value: "chat_ai", label: "Chat" },
  { value: "timetable", label: "Timetable" },
  { value: "calendar", label: "Calendar" },
  { value: "login_auth", label: "Signing in" },
  { value: "performance", label: "Speed" },
  { value: "ui_ux", label: "Design" },
  { value: "other", label: "Other" },
]

export function BugReportModal({ open, onClose }: BugReportModalProps) {
  return (
    <>
      {open ? (
        <BugReportDialog key="bug-report-dialog" onClose={onClose} />
      ) : null}
    </>
  )
}

function BugReportDialog({ onClose }: { onClose: () => void }) {
  const { data: session } = useSession()
  const [queryText, setQueryText] = useState("")
  const [category, setCategory] = useState("other")
  const [restored, setRestored] = useState(false)
  useFormDraft(
    draftKey(chatStorageScope(session?.user), "bug-report"),
    { queryText, category }, { queryText: "", category: "other" },
    (saved) => {
      setQueryText(saved.queryText)
      setCategory(saved.category)
      setRestored(true)
    },
  )
  const [image, setImage] = useState<File | null>(null)
  const [preview, setPreview] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const { show, clear, clearEdited, field, choice, error: fieldError } = useFieldErrors<"bug" | "image">()
  const screenshotsEnabled = (process.env.NEXT_PUBLIC_BUG_REPORT_SCREENSHOTS ?? (process.env.NODE_ENV === "production" ? "false" : "true")) === "true"
  const fileInputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    return () => {
      if (preview) URL.revokeObjectURL(preview)
    }
  }, [preview])

  const handleImageChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0] ?? null
    if (!file) return

    if (file.size > 5 * 1024 * 1024) {
      show({ image: "Screenshot must be under 5 MB" })
      e.target.value = ""
      return
    }
    clear("image")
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
    if (!show({ bug: !queryText.trim() ? "Say what went wrong first." : undefined })) return

    setSubmitting(true)
    try {
      const fd = new FormData()
      fd.append("query_text", queryText.trim())
      fd.append("category", category)
      if (image) fd.append("image", image, image.name)

      const key = idempotencyKey("bug-report", [queryText.trim(), category, image?.name, image?.size])
      const res = await fetch("/api/bug-report", { method: "POST", headers: idempotencyHeader(key), body: fd })
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { error?: string }
        throw new Error(body.error ?? "Submission failed")
      }

      settleIdempotencyKey(key)
      flushSync(() => { setQueryText(""); setCategory("other") })
      toast.success("Thanks. Your report is in.")
      onClose()
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not submit report")
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog label="Report a bug" onClose={onClose}
      className="mx-auto mb-0 mt-auto max-h-[92dvh] w-full max-w-md overflow-y-auto rounded-t-3xl p-6 shadow-xl sm:my-auto sm:rounded-2xl">
        <div className="mx-auto mb-4 h-1 w-10 rounded-full bg-input sm:hidden" aria-hidden="true" />
        <div className="mb-5 flex items-center justify-between">
          <div>
            <h2 className="text-lg font-semibold tracking-tight text-foreground">Report a bug</h2>
            <p className="mt-0.5 text-sm text-quiet">
              {session?.user?.email ? `Sent as ${session.user.email}.` : "Tell us what broke."}
            </p>
          </div>
          <Button variant="ghost" size="icon"
            onClick={onClose}
            aria-label="Close"
           
          >
            <X className="size-5" />
          </Button>
        </div>

        <form noValidate onChange={clearEdited} onSubmit={handleSubmit} className="flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <span className="text-xs font-medium text-aura-navy-soft">What is it about?</span>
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
                      "rounded-full border px-3 py-1.5 text-sm font-medium transition-colors",
                      selected
                        ? "border-accent-foreground bg-accent text-accent-foreground"
                        : "border-input text-aura-slate hover:border-hover-line hover:bg-accent hover:text-foreground",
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
              <label htmlFor={field("bug").id} className="text-xs font-medium text-aura-navy-soft">
                What went wrong?
              </label>
              {queryText.length > 4500 ? (
                <span className="text-xs tabular-nums text-quiet">{5000 - queryText.length} letters left</span>
              ) : null}
            </div>
            <textarea
              {...field("bug")}
              rows={4}
              value={queryText}
              onChange={(e) => setQueryText(e.target.value)}
              placeholder="What did you do, and what happened instead?"
              maxLength={5000}
              required
              className={`${inputClass} resize-none`}
            />
            <FieldError {...fieldError("bug")} />
            {restored && queryText ? (
              <p className="flex items-center justify-between gap-3 text-xs text-aura-slate">
                This is what you wrote earlier.
                <button type="button" className="font-semibold text-aura-cobalt-hover hover:underline"
                  onClick={() => { setQueryText(""); setCategory("other"); setRestored(false) }}>
                  Start over
                </button>
              </p>
            ) : null}
          </div>

          {screenshotsEnabled && (
            <div className="flex flex-col gap-1.5">
              <span className="text-xs font-medium text-aura-navy-soft">
                Screenshot <span className="font-normal text-quiet">(optional)</span>
              </span>

              {preview ? (
                <div className="relative overflow-hidden rounded-xl border border-border bg-aura-surface-subtle">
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
                    className="absolute right-2 top-2 rounded-full bg-overlay/80 p-1 text-white transition-colors hover:bg-red-600"
                  >
                    <X className="size-4" />
                  </button>
                  <div className="border-t border-border px-3 py-1.5 text-2xs text-quiet">
                    {image?.name ?? "screenshot"}
                  </div>
                </div>
              ) : (
                <button
                  {...choice("image")}
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  className={cn(
                    "flex h-24 w-full flex-col items-center justify-center gap-1 rounded-xl border border-dashed border-input bg-aura-surface-subtle text-sm text-quiet transition-colors",
                    "hover:border-aura-cobalt hover:bg-accent hover:text-aura-cobalt-hover",
                  )}
                >
                  <ImagePlus className="size-5" />
                  <span className="text-xs font-medium">Click to attach a screenshot</span>
                  <span className="text-2xs text-quiet">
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
              <FieldError {...fieldError("image")} />
            </div>
          )}

          <div className="mt-1 flex items-center justify-end gap-2">
            <Button variant="outline"
              onClick={onClose}
             
            >
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={submitting}
             
            >
              {submitting ? "Submitting…" : "Submit report"}
            </Button>
          </div>
        </form>
    </Dialog>
  )
}
