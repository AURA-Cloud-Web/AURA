"use client"

import { useEffect, useRef } from "react"
import { ArrowUpRight, ChevronRight, FileText } from "lucide-react"
import { useDocumentViewer } from "@/hooks/use-document-viewer"
import type { Citation } from "@/lib/chat-types"

export function lineLabel({ startLine, endLine }: Pick<Citation, "startLine" | "endLine">) {
  if (!startLine || startLine < 1 || !Number.isSafeInteger(startLine)) return null
  if (endLine === undefined || endLine === startLine) return `Line ${startLine}`
  if (!Number.isSafeInteger(endLine) || endLine < startLine) return null
  return `Lines ${startLine}–${endLine}`
}

export function SourceReference({ citation, index, inline = false }: {
  citation: Citation
  index: number
  inline?: boolean
}) {
  const { openDocument, prefetchDocument } = useDocumentViewer()
  const idle = useRef<number | null>(null)
  function cancelPrefetch() {
    if (idle.current !== null) window.cancelIdleCallback(idle.current)
    idle.current = null
  }
  useEffect(() => cancelPrefetch, [citation.path])
  const title = citation.title?.trim() || citation.file
  const external = !citation.path && /^https?:\/\//i.test(citation.file)
  const meta = [lineLabel(citation), citation.visibility || citation.authorization?.join(", ")].filter(Boolean).join(", ")
  const label = inline ? `View source ${index}: ${title}` : undefined
  const style = inline
    ? "mx-0.5 inline-flex min-h-6 min-w-6 items-center justify-center rounded-md bg-blue-50 px-1 align-baseline text-xs font-semibold text-aura-cobalt-hover"
    : "flex min-h-12 w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left text-sm text-aura-navy-soft"
  const interactive = style + " transition-colors hover:bg-blue-100 hover:text-aura-cobalt-hover"
  const content = inline ? index : (
    <>
      <span className="min-w-5 text-center text-xs font-semibold tabular-nums text-aura-cobalt-hover">
        {(external || citation.path) && <span className="sr-only">View source </span>}{index}
      </span>
      <FileText className="size-4 shrink-0 text-aura-slate" />
      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        <span className="block font-medium">{title}</span>
        {meta && <span className="block text-xs text-aura-slate">{meta}</span>}
      </span>
      {citation.path ? <ChevronRight className="size-4 shrink-0" /> : external && <ArrowUpRight className="size-4 shrink-0" />}
    </>
  )

  if (citation.path) {
    const target = { path: citation.path, title, startLine: citation.startLine, endLine: citation.endLine }
    return (
      <button type="button" className={interactive} title={title} aria-label={label}
        onMouseEnter={() => {
          if (!window.matchMedia("(hover: hover)").matches) return
          if (!window.requestIdleCallback) return prefetchDocument(target)
          cancelPrefetch()
          idle.current = window.requestIdleCallback(() => {
            idle.current = null
            prefetchDocument(target)
          }, { timeout: 500 })
        }}
        onMouseLeave={cancelPrefetch}
        onClick={() => { cancelPrefetch(); openDocument(target) }}>
        {content}
      </button>
    )
  }
  if (external) {
    return <a className={interactive} aria-label={label} title={title} href={citation.file}
      target="_blank" rel="noopener noreferrer">{content}</a>
  }
  return <span className={style} title={title}>{content}</span>
}

export function Sources({ citations }: { citations: Citation[] }) {
  return (
    <section className="mt-5 border-t border-aura-border pt-3" aria-label="Sources">
      <h3 className="mb-1 text-xs font-semibold text-aura-slate">
        {citations.length} {citations.length === 1 ? "source" : "sources"}
      </h3>
      {citations.map((citation, i) => (
        <SourceReference key={i} citation={citation} index={i + 1} />
      ))}
    </section>
  )
}
