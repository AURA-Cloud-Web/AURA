import type { ReactNode } from "react"
import { WelcomeMark } from "@/components/ui/welcome-mark"

/** A whole page with one thing to say: what happened, and what to do now. */
export function PageMessage({ title, children, actions }: { title: string; children: ReactNode; actions: ReactNode }) {
  return (
    <main id="main-content" className="flex min-h-dvh flex-col items-center justify-center bg-background px-6 py-16 text-center">
      <WelcomeMark className="w-full max-w-md" />
      <h1 className="mt-8 text-2xl font-semibold tracking-tight text-foreground sm:text-3xl">{title}</h1>
      <p className="mt-2 max-w-md text-pretty text-base text-aura-slate">{children}</p>
      <div className="mt-6 flex flex-wrap justify-center gap-2">{actions}</div>
    </main>
  )
}
