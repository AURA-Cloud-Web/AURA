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
