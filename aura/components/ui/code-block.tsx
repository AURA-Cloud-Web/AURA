"use client"

import { useEffect, useRef, useState } from "react"
import { Check, Copy } from "lucide-react"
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
      /* clipboard unavailable */
    }
  }

  return (
    <div className="group/code relative my-3 overflow-hidden rounded-xl border border-[#dce6f7] bg-[#f8fbff] shadow-xs">
      <div className="flex items-center justify-between border-b border-[#dce6f7] bg-[#eef4ff] px-3.5 py-1.5">
        <span className="font-mono text-[11px] font-medium uppercase tracking-wide text-[#475d85]">
          {language || "code"}
        </span>
        <button
          type="button"
          onClick={handleCopy}
          aria-label={copied ? "Copied" : "Copy code"}
          className={cn(
            "inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium transition-colors",
            "text-[#475d85] hover:bg-white hover:text-[#0b1b3b]",
          )}
        >
          {copied ? (
            <>
              <Check className="size-3.5 text-[#2563eb]" />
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
      <pre className="overflow-x-auto bg-[#f8fbff] p-4 text-[13px] leading-relaxed">
        <code className="font-mono text-[#0b1b3b]">{code}</code>
      </pre>
    </div>
  )
}
