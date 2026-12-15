import React from "react"
import ReactMarkdown from "react-markdown"
import remarkGfm from "remark-gfm"
import rehypeSanitize, { defaultSchema } from "rehype-sanitize"
import { CodeBlock } from "@/components/ui/code-block"

import { Citation } from "@/lib/chat-types"
import { useDocumentViewer } from "@/hooks/use-document-viewer"

const sanitizeSchema = {
  ...defaultSchema,
  tagNames: (defaultSchema.tagNames ?? []).filter((tag) => tag !== "img"),
  protocols: {
    ...defaultSchema.protocols,
    href: [...(defaultSchema.protocols?.href ?? []), "#"],
  },
  attributes: {
    ...defaultSchema.attributes,
    "*": [...(defaultSchema.attributes?.["*"] ?? []), "className", "data-highlighted"],
  }
}

interface MarkdownContentProps {
  content: string
  citations?: Citation[]
  highlightStart?: number
  highlightEnd?: number
  sanitize?: boolean
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function shouldHighlight(node: any, highlightStart?: number, highlightEnd?: number) {
  if (!node || !node.position || !highlightStart) return undefined
  const start = node.position.start.line
  const end = node.position.end.line
  const targetEnd = highlightEnd ?? highlightStart
  if (start <= targetEnd && end >= highlightStart) return "true"
  if (targetEnd === highlightStart && start - 1 <= highlightStart && end + 1 >= highlightStart) {
    return "true"
  }
  return undefined
}

function InlineCitation({ index, citation }: { index: number; citation: Citation }) {
  const { openDocument, prefetchDocument } = useDocumentViewer()
  const hasSource = Boolean(citation.path)

  if (!hasSource) {
    return (
      <span className="mx-0.5 inline-flex items-center justify-center rounded-full border border-[#dce6f7] bg-[#eff5ff] px-1.5 py-0.5 text-[10px] font-semibold text-[#475d85]">
        {index}
      </span>
    )
  }

  const viewerTarget = {
    path: citation.path!,
    title: citation.title ?? citation.file,
    startLine: citation.startLine,
    endLine: citation.endLine,
  }

  return (
    <button
      type="button"
      onMouseEnter={() => {
        if (typeof window !== "undefined" && window.innerWidth < 768) return
        prefetchDocument(viewerTarget)
      }}
      onClick={() => openDocument(viewerTarget)}
      className="mx-0.5 inline-flex cursor-pointer items-center justify-center rounded-full border border-blue-200 bg-blue-50 px-1.5 py-0.5 text-[10px] font-semibold text-[#1d4ed8] transition-colors hover:bg-[#2563eb] hover:text-white"
      aria-label={`View source: ${citation.title ?? citation.file}`}
    >
      {index}
    </button>
  )
}

function processCitationChildren(children: React.ReactNode, citations?: Citation[]) {
  if (!citations || citations.length === 0) return children

  return React.Children.map(children, (child, i) => {
    if (typeof child !== "string") return child

    const parts = child.split(/(\[\d+\])/g)
    return parts.map((part, idx) => {
      const match = part.match(/^\[(\d+)\]$/)
      if (match) {
        const index = parseInt(match[1], 10)
        const citation = citations[index - 1]
        if (!citation) return part
        return <InlineCitation key={`cit-${idx}-${i}`} index={index} citation={citation} />
      }
      return part
    })
  })
}

function MarkdownContentInner({ content, citations, highlightStart, highlightEnd, sanitize = true }: MarkdownContentProps) {
  const containerRef = React.useRef<HTMLDivElement>(null)

  React.useEffect(() => {
    if (highlightStart) {
      const timer = setTimeout(() => {
        const el = containerRef.current?.querySelector("[data-highlighted='true']")
        if (el) {
          el.scrollIntoView({ block: "center", behavior: "smooth" })
        }
      }, 120)
      return () => clearTimeout(timer)
    }
  }, [highlightStart, highlightEnd, content])

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const rehypePlugins = sanitize ? [[rehypeSanitize, sanitizeSchema]] as any : []

  return (
    <div ref={containerRef} className="chat-v2-prose max-w-none">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={rehypePlugins}
        components={{
          p({ node, children, ...props }) {
            return <p {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)}>{processCitationChildren(children, citations)}</p>
          },
          li({ node, children, ...props }) {
            return <li {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)}>{processCitationChildren(children, citations)}</li>
          },
          td({ node, children, ...props }) {
            return <td {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)}>{processCitationChildren(children, citations)}</td>
          },
          h1: ({ node, ...props }) => <h1 {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)} />,
          h2: ({ node, ...props }) => <h2 {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)} />,
          h3: ({ node, ...props }) => <h3 {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)} />,
          h4: ({ node, ...props }) => <h4 {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)} />,
          ul: ({ node, ...props }) => <ul {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)} />,
          ol: ({ node, ...props }) => <ol {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)} />,
          blockquote: ({ node, ...props }) => <blockquote {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)} />,
          table: ({ node, ...props }) => <table {...props} data-highlighted={shouldHighlight(node, highlightStart, highlightEnd)} />,
          a({ href, children, ...props }) {
            if (href?.startsWith("#citation-")) {
              const index = parseInt(href.replace("#citation-", ""), 10)
              const citation = citations?.[index - 1]
              if (citation) {
                return <InlineCitation index={index} citation={citation} />
              }
            }
            return (
              <a href={href} {...props} target="_blank" rel="noopener noreferrer">
                {children}
              </a>
            )
          },
          // eslint-disable-next-line @typescript-eslint/no-unused-vars
          code({ node, className, children, ...props }) {
            const match = /language-(\w+)/.exec(className || "")
            const text = String(children).replace(/\n$/, "")
            const isMultiline = text.includes("\n") || Boolean(match)

            if (!isMultiline) {
              return (
                <code className={className} {...props}>
                  {children}
                </code>
              )
            }

            return <CodeBlock code={text} language={match?.[1]} />
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  )
}

export const MarkdownContent = React.memo(MarkdownContentInner)
