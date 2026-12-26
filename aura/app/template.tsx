import type { ReactNode } from "react"
import { PageTransition } from "@/components/ui/page-transition"

// A template is new for every page at its level, which is what the transition needs.
export default function Template({ children }: { children: ReactNode }) {
  return <PageTransition>{children}</PageTransition>
}
