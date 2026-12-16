import React from "react"
import ReactMarkdown from "react-markdown"
import remarkGfm from "remark-gfm"
import rehypeSanitize, { defaultSchema } from "rehype-sanitize"
import { CodeBlock } from "@/components/ui/code-block"

import { Citation } from "@/lib/chat-types"
import { SourceReference } from "@/components/ui/source-reference"

const sanitizeSchema = {
  ...defaultSchema,
  tagNames: (defaultSchema.tagNames ?? []).filter((tag) => tag !== "img"),
  protocols: {
    ...defaultSchema.protocols,
    href: [...(defaultSchema.protocols?.href ?? []), "#"],
  },
  attributes: {
    ...defaultSchema.attributes,
    "*": [...(defaultSchema.attributes?.["*"] ?? []), "className"],
  }
}

interface MarkdownContentProps {
  content: string
  citations?: Citation[]
  sanitize?: boolean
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
        return <SourceReference inline key={`cit-${idx}-${i}`} index={index} citation={citation} />
      }
      return part
    })
  })
}

function MarkdownContentInner({ content, citations, sanitize = true }: MarkdownContentProps) {
  return (
    <div className="chat-v2-prose min-w-0">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={sanitize ? [[rehypeSanitize, sanitizeSchema]] : []}
        components={{
          p: ({ children }) => <p>{processCitationChildren(children, citations)}</p>,
          li: ({ children }) => <li>{processCitationChildren(children, citations)}</li>,
          td: ({ children, style }) => <td style={style}>{processCitationChildren(children, citations)}</td>,
          table: ({ children }) => (
            <div className="table-scroll chat-v2-scroll" role="region" aria-label="Scrollable table" tabIndex={0}>
              <table>{children}</table>
            </div>
          ),
          a({ href, children }) {
            if (href?.startsWith("#citation-")) {
              const index = Number(href.slice("#citation-".length))
              const citation = citations?.[index - 1]
              return citation ? <SourceReference inline index={index} citation={citation} /> : <>{children}</>
            }
            return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
          },
          pre({ children }) {
            const child = React.Children.toArray(children)[0]
            if (!React.isValidElement<{ className?: string; children?: React.ReactNode }>(child)) {
              return <pre>{children}</pre>
            }
            const language = /language-(\S+)/.exec(child.props.className ?? "")?.[1]
            return <CodeBlock code={String(child.props.children ?? "").replace(/\n$/, "")} language={language} />
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  )
}

export const MarkdownContent = React.memo(MarkdownContentInner)
