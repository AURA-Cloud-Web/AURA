"use client"

import { useLayoutEffect, useRef, type ReactNode } from "react"

interface DialogProps {
  label: string
  className: string
  children: ReactNode
  onClose: () => void
}

/** Mount while open. Native modality keeps the background inert and restores focus. */
export function Dialog({ label, className, children, onClose }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null)
  // Close before React detaches the dialog so the browser can return focus
  // to the opener, including when Escape closes a nested confirmation.
  useLayoutEffect(() => {
    const dialog = ref.current!
    if (!dialog.showModal) {
      dialog.setAttribute("open", "")
      return
    }
    dialog.showModal()
    return () => dialog.close()
  }, [])

  return (
    <dialog
      ref={ref}
      aria-label={label}
      className={`aura-dialog bg-card text-aura-navy backdrop:bg-overlay/30 dark:backdrop:bg-overlay/65 ${className}`}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onClick={(event) => {
        if (event.target !== event.currentTarget) return
        const rect = event.currentTarget.getBoundingClientRect()
        if (event.clientX < rect.left || event.clientX > rect.right ||
            event.clientY < rect.top || event.clientY > rect.bottom) onClose()
      }}
    >
      {children}
    </dialog>
  )
}

export function ConfirmChatRemoval({ title, clear = false, onClose, onConfirm }: {
  title: string
  clear?: boolean
  onClose: () => void
  onConfirm: () => void
}) {
  const action = clear ? "Clear chat" : "Delete chat"
  return (
    <Dialog label={action} onClose={onClose} className="m-auto w-[min(24rem,90vw)] rounded-2xl p-6 shadow-xl">
      <h2 className="text-lg font-semibold">{action}?</h2>
      <p className="mt-2 text-sm leading-relaxed text-aura-slate">
        {clear ? "This removes all messages in " : "This permanently deletes "}
        <strong className="text-aura-navy [overflow-wrap:anywhere]">{title}</strong>. This can’t be undone.
      </p>
      <div className="mt-6 flex justify-end gap-2 text-sm font-medium">
        <button type="button" onClick={onClose} className="rounded-lg px-4 py-2.5 hover:bg-aura-canvas">Cancel</button>
        <button type="button" onClick={() => { onClose(); onConfirm() }}
          className="rounded-lg bg-red-700 px-4 py-2.5 text-white hover:bg-red-800">{action}</button>
      </div>
    </Dialog>
  )
}
