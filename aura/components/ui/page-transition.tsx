import { ViewTransition, type ReactNode } from "react"

/**
 * Fades one page out and the next one in. The animation is in globals.css
 * under "Page transitions". Browsers without view transitions, and people who
 * asked for less motion, get the plain change.
 */
export function PageTransition({ children }: { children: ReactNode }) {
  return (
    <ViewTransition enter="page-change" exit="page-change" default="none">
      {children}
    </ViewTransition>
  )
}
