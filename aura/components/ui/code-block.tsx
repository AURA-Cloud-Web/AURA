"use client"

import { useEffect, useRef, useState } from "react"
import { Check, Copy } from "lucide-react"
import { toast } from "sonner"
import { cn } from "@/lib/utils"

interface CodeBlockProps {
  code: string
  language?: string
}

export function CodeBlock({ code, language }: CodeBlockProps) {
  const [copied, setCopied] = useState(false)
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current)
    }
  }, [])

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code)
      setCopied(true)
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current)
      copyTimerRef.current = setTimeout(() => setCopied(false), 1500)
    } catch {
      toast.error("Couldn’t copy code. Select the text and copy it manually.")
    }
  }

  return (
    <div className="group/code relative my-3 overflow-hidden rounded-xl border border-border bg-aura-surface-subtle shadow-xs">
      <div className="flex items-center justify-between border-b border-border bg-muted px-3.5 py-1.5">
        <span className="truncate font-mono text-[11px] font-medium uppercase tracking-wide text-aura-slate">
          {language || "code"}
        </span>
        <button
          type="button"
          onClick={handleCopy}
          aria-label={copied ? "Copied" : "Copy code"}
          className={cn(
            "inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium transition-colors",
            "text-aura-slate hover:bg-card hover:text-foreground",
          )}
        >
          {copied ? (
            <>
              <Check className="size-3.5 text-aura-cobalt" />
              Copied
            </>
          ) : (
            <>
              <Copy className="size-3.5" />
              Copy
            </>
          )}
        </button>
      </div>
      <pre tabIndex={0} aria-label="Code" className="overflow-x-auto bg-aura-surface-subtle p-4 text-[13px] leading-relaxed">
        <code className="font-mono text-foreground">{code}</code>
      </pre>
    </div>
  )
}
