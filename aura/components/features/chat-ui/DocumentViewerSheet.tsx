"use client"

import { useEffect, useMemo, useRef, useState } from "react"
import { AnimatePresence, motion } from "framer-motion"
import { FileText, Loader2, X } from "lucide-react"

import { useDocumentViewer } from "@/hooks/use-document-viewer"
import { MarkdownContent } from "@/components/ui/markdown-content"
import { getCachedDocument, prefetchDocumentContent } from "@/lib/document-cache"

interface FetchState {
  status: "idle" | "loading" | "loaded" | "error"
  content?: string
  error?: string
}

export function DocumentViewerSheet() {
  const { target, isOpen, closeDocument } = useDocumentViewer()

  return (
    <AnimatePresence>
      {isOpen && target ? (
        <DocumentViewerPanel key={target.path} target={target} onClose={closeDocument} />
      ) : null}
    </AnimatePresence>
  )
}

function DocumentViewerPanel({
  target,
  onClose,
}: {
  target: { path: string; title?: string; startLine?: number; endLine?: number }
  onClose: () => void
}) {
  const [state, setState] = useState<FetchState>(() => {
    const cached = getCachedDocument(target.path)
    return cached !== undefined
      ? { status: "loaded", content: cached }
      : { status: "idle" }
  })
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const closeButtonRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose()
    }
    document.addEventListener("keydown", handleEscape)
    closeButtonRef.current?.focus()
    return () => document.removeEventListener("keydown", handleEscape)
  }, [onClose])

  useEffect(() => {
    const cached = getCachedDocument(target.path)
    if (cached !== undefined) {
      setState({ status: "loaded", content: cached })
      return
    }
    let cancelled = false
    setState({ status: "loading" })
    void prefetchDocumentContent(target.path)
      .then((content) => {
        if (cancelled) return
        setState({ status: "loaded", content })
      })
      .catch((err: Error) => {
        if (cancelled) return
        setState({ status: "error", error: err.message })
      })
    return () => {
      cancelled = true
    }
  }, [target.path])

  const { strippedContent, startLine, endLine } = useMemo(() => {
    const rawLines = state.content?.split("\n") ?? []
    let offset = 0
    if (rawLines[0]?.trim() === "---") {
      const frontmatterEndIndex = rawLines.findIndex((line, i) => i > 0 && line.trim() === "---")
      if (frontmatterEndIndex !== -1) {
        offset = frontmatterEndIndex + 1
      }
    }

    const strippedLines = rawLines.slice(offset)
    let sLine = target.startLine ? Math.max(1, target.startLine - offset) : undefined
    let eLine = target.endLine
      ? Math.max(1, target.endLine - offset)
      : sLine

    if (sLine !== undefined && strippedLines.length > 0) {
      const idx = sLine - 1
      if (idx >= 0 && idx < strippedLines.length && !strippedLines[idx].trim()) {
        if (idx > 0 && /^#{1,6}\s/.test(strippedLines[idx - 1])) {
          sLine = idx
        } else if (idx + 1 < strippedLines.length && strippedLines[idx + 1].trim()) {
          sLine = idx + 2
        }
      }

      if (eLine === undefined || eLine <= sLine) {
        let scan = sLine
        while (scan < strippedLines.length) {
          const line = strippedLines[scan]
          if (/^#{1,3}\s/.test(line) && scan >= sLine) {
            break
          }
          scan++
          if (scan - sLine >= 35) break
        }
        eLine = Math.max(sLine, scan)
      }
    }

    return {
      strippedContent: strippedLines.join("\n"),
      startLine: sLine,
      endLine: eLine,
    }
  }, [state.content, target.startLine, target.endLine])

  return (
    <>
      <motion.div
        className="fixed inset-0 z-40 bg-[#0b1b3b]/30 backdrop-blur-xs"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        onClick={onClose}
        aria-hidden="true"
      />
      <motion.aside
        role="dialog"
        aria-modal="true"
        aria-label={target.title ?? "Source document"}
        className="fixed inset-y-0 right-0 z-50 flex w-full max-w-xl flex-col border-l border-[#dce6f7] bg-white shadow-2xl"
        initial={{ x: "100%" }}
        animate={{ x: 0 }}
        exit={{ x: "100%" }}
        transition={{ type: "spring", stiffness: 320, damping: 32 }}
      >
        <div className="flex items-center justify-between gap-3 border-b border-[#dce6f7] bg-[#f8fbff] px-5 py-3.5">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-[#eff6ff] text-[#2563eb]">
              <FileText className="size-4" />
            </span>
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold text-[#0b1b3b]">
                {target.title ?? target.path}
              </p>
              <p className="truncate text-xs text-[#64748b]">{target.path}</p>
            </div>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            aria-label="Close document viewer"
            className="shrink-0 rounded-lg p-1.5 text-[#566a8f] transition-colors hover:bg-white hover:text-[#0b1b3b]"
          >
            <X className="size-5" />
          </button>
        </div>

        <div ref={scrollRef} className="chat-v2-scroll flex-1 overflow-y-auto bg-white">
          {state.status === "loading" || state.status === "idle" ? (
            <div className="flex h-full items-center justify-center gap-2 text-sm text-[#566a8f]">
              <Loader2 className="size-4 animate-spin text-[#2563eb]" />
              Loading source…
            </div>
          ) : state.status === "error" ? (
            <div className="p-5 text-sm text-red-600">{state.error}</div>
          ) : (
            <div className="px-6 py-6 font-sans text-[15px] leading-relaxed text-[#243656]">
              <MarkdownContent
                content={strippedContent}
                highlightStart={startLine}
                highlightEnd={endLine}
                sanitize={false}
              />
            </div>
          )}
        </div>
      </motion.aside>
    </>
  )
}
