"use client"

import { useEffect, useState } from "react"
import { FileText, Loader2, X } from "lucide-react"
import { useDocumentViewer, type DocumentViewerTarget } from "@/hooks/use-document-viewer"
import { Dialog } from "@/components/ui/dialog"
import { MarkdownContent } from "@/components/ui/markdown-content"
import { lineLabel } from "@/components/ui/source-reference"
import { getCachedDocument, prefetchDocumentContent } from "@/lib/document-cache"

export function DocumentViewerSheet() {
  const { target, isOpen, closeDocument } = useDocumentViewer()
  return isOpen && target
    ? <DocumentViewerPanel key={target.path} target={target} onClose={closeDocument} />
    : null
}

function DocumentViewerPanel({ target, onClose }: { target: DocumentViewerTarget; onClose: () => void }) {
  const [content, setContent] = useState(() => getCachedDocument(target.path))
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (content !== undefined) return
    let cancelled = false
    void prefetchDocumentContent(target.path).then(
      text => { if (!cancelled) setContent(text) },
      () => { if (!cancelled) setFailed(true) },
    )
    return () => { cancelled = true }
  }, [target.path, content, attempt])

  return (
    <Dialog label={target.title || "Source document"} onClose={onClose}
      className="ml-auto mr-0 h-dvh max-h-dvh w-full max-w-xl shadow-xl">
      <div className="flex h-full flex-col">
        <div className="flex items-center gap-3 border-b border-aura-border bg-aura-canvas px-4 py-3">
          <FileText className="size-5 shrink-0 text-aura-cobalt" />
          <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
            <h2 className="text-sm font-semibold">{target.title || target.path}</h2>
            {target.title !== target.path && <p className="text-xs text-aura-slate">{target.path}</p>}
          </div>
          <button type="button" onClick={onClose} aria-label="Close document viewer"
            className="rounded-lg p-2.5 text-aura-slate hover:bg-card hover:text-aura-navy">
            <X className="size-5" />
          </button>
        </div>
        <div className="chat-v2-scroll flex-1 overflow-y-auto overscroll-contain p-5 text-[15px] leading-relaxed sm:p-6">
          {failed ? (
            <div role="alert" className="text-sm">
              <p>This document couldn’t be opened. It may be unavailable or require different access.</p>
              <button type="button" className="mt-3 py-2 font-medium text-aura-cobalt-hover hover:underline"
                onClick={() => { setFailed(false); setAttempt(n => n + 1) }}>Try again</button>
            </div>
          ) : content === undefined ? (
            <div role="status" className="flex items-center gap-2 text-sm text-aura-slate">
              <Loader2 className="size-4 animate-spin" /> Loading source…
            </div>
          ) : <SourceDocument content={content} target={target} />}
        </div>
      </div>
    </Dialog>
  )
}

function SourceDocument({ content, target }: { content: string; target: DocumentViewerTarget }) {
  // The API numbers the original file, including front matter. Never extend a single
  // line to the next heading or label adjacent Markdown blocks as cited evidence.
  const lines = content.split("\n")
  const frontMatterEnd = lines[0]?.trim() === "---"
    ? lines.findIndex((line, i) => i > 0 && line.trim() === "---")
    : -1
  const label = lineLabel(target)
  const start = target.startLine
  const end = target.endLine ?? start
  const excerpt = label && start && end && start > frontMatterEnd + 1 && end <= lines.length
    ? lines.slice(start - 1, end).join("\n").trim()
    : ""
  return (
    <>
      {start !== undefined && (
        <section className="mb-6 rounded-r-lg border-l-4 border-accent-foreground bg-accent p-4">
          {excerpt ? (
            <>
              <h3 className="mb-2 text-xs font-semibold text-aura-cobalt-hover">{label}</h3>
              <blockquote className="max-h-[38dvh] overflow-auto whitespace-pre-wrap [overflow-wrap:anywhere]">{excerpt}</blockquote>
            </>
          ) : <p className="text-sm text-aura-slate">The cited passage couldn’t be located in this version.</p>}
        </section>
      )}
      <h3 className="mb-4 border-b border-aura-border pb-2 text-sm font-semibold text-aura-slate">Full document</h3>
      <MarkdownContent content={lines.slice(frontMatterEnd + 1).join("\n")} sanitize={false} />
    </>
  )
}
