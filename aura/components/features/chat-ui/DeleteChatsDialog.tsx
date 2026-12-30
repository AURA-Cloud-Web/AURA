"use client"

import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Dialog } from "@/components/ui/dialog"
import { toastError, toastSuccess } from "@/lib/toast"

interface DeleteChatsDialogProps {
  /** Signed-in people have the same chats on all their devices. */
  onAccount: boolean
  onDelete: () => Promise<void>
  onClose: () => void
}

export function DeleteChatsDialog({ onAccount, onDelete, onClose }: DeleteChatsDialogProps) {
  const [deleting, setDeleting] = useState(false)

  const confirm = async () => {
    setDeleting(true)
    try {
      await onDelete()
      toastSuccess("All chats deleted")
      onClose()
    } catch {
      toastError("Could not delete your chats. Check your connection and try again.")
      setDeleting(false)
    }
  }

  return (
    <Dialog label="Delete all chats" onClose={() => { if (!deleting) onClose() }}
      className="mx-auto mb-0 mt-auto w-full max-w-md rounded-t-3xl p-6 shadow-xl sm:my-auto sm:rounded-2xl">
      <h2 className="text-lg font-semibold tracking-tight text-foreground">Delete all chats?</h2>
      <p className="mt-2 text-pretty text-sm leading-relaxed text-aura-slate">
        {onAccount
          ? "This deletes every chat on all your devices, and what AURA remembers from them. Your timetable, goals and bookings stay."
          : "This deletes every chat in this browser."}{" "}
        You can&apos;t undo it.
      </p>
      <div className="mt-6 flex justify-end gap-2">
        <Button variant="outline" onClick={onClose} disabled={deleting}>Cancel</Button>
        <Button variant="destructive" onClick={() => void confirm()} disabled={deleting}>
          {deleting ? "Deleting…" : "Delete all"}
        </Button>
      </div>
    </Dialog>
  )
}
