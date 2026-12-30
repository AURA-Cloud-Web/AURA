import type { ReactNode } from "react"
import Link from "next/link"
import { BrandMark } from "@/components/ui/brand-mark"
import { ThemeToggle } from "@/components/ui/theme-toggle"

/** A public document: the brand on top, then text at a width that is easy to read. */
export function LegalPage({ title, updated, other, intro, children }: {
  title: string
  updated: { iso: string; label: string }
  other: { href: string; label: string }
  intro: ReactNode
  children: ReactNode
}) {
  return (
    <div className="min-h-dvh bg-background text-foreground">
      <header className="border-b border-border px-4 sm:px-6">
        <div className="mx-auto flex h-16 max-w-3xl items-center justify-between">
          <Link href="/" aria-label="AURA home" className="flex min-h-10 items-center gap-2.5">
            <BrandMark className="size-8" />
            <span className="text-xl font-bold tracking-tight">AURA</span>
          </Link>
          <div className="flex items-center gap-2">
            <Link href={other.href} className="inline-flex min-h-10 items-center px-2 text-sm font-medium text-aura-slate hover:text-foreground hover:underline">
              {other.label}
            </Link>
            <ThemeToggle />
          </div>
        </div>
      </header>
      <main id="main-content" className="mx-auto max-w-3xl px-4 py-10 sm:px-6 sm:py-14">
        <h1 className="text-3xl font-semibold tracking-[-0.035em] sm:text-4xl">{title}</h1>
        <p className="mt-3 max-w-prose text-pretty text-base leading-relaxed text-aura-slate sm:text-lg">{intro}</p>
        <p className="mt-3 text-sm text-quiet">
          Updated <time dateTime={updated.iso}>{updated.label}</time>
        </p>
        <div className="mt-10 space-y-10 [overflow-wrap:anywhere] [&_section:nth-of-type(n+3)]:[content-visibility:auto] [&_section:nth-of-type(n+3)]:[contain-intrinsic-size:auto_24rem]">{children}</div>
      </main>
    </div>
  )
}
