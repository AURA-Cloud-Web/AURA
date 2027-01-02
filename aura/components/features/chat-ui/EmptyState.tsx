"use client"

import { useEffect, useState, type ReactNode } from "react"
import Link from "next/link"
import { WelcomeMark } from "@/components/ui/welcome-mark"
import {
  ArrowUpRight,
  GraduationCap,
  Home,
  Award,
  ClipboardList,
  Landmark,
  FileText,
  CalendarDays,
  Target,
  CalendarCheck,
  Compass,
} from "lucide-react"
import { useSession } from "next-auth/react"
import { chatStorageScope } from "@/lib/auth/chat-storage"
import { InstallPromptBanner } from "./InstallPromptBanner"
import { WelcomeTour } from "./WelcomeTour"

interface EmptyStateProps {
  onSelectPrompt: (text: string) => void
  composer?: ReactNode
  userName?: string
  isFirstVisit?: boolean
  disabled?: boolean
}

const STARTER_PROMPTS = [
  {
    prompt: "What programs does DAU offer?",
    icon: GraduationCap,
    tone: "text-chart-1",
  },
  {
    prompt: "How do I apply for the next intake?",
    icon: ClipboardList,
    tone: "text-chart-2",
  },
  {
    prompt: "Tell me about campus hostel facilities.",
    icon: Home,
    tone: "text-chart-4",
  },
  {
    prompt: "What scholarships are available?",
    icon: Award,
    tone: "text-chart-3",
  },
] as const

const STUDENT_STARTER_PROMPTS = [
  {
    prompt: "What are my classes today?",
    icon: CalendarDays,
    tone: "text-chart-1",
  },
  {
    prompt: "What is the attendance policy?",
    icon: ClipboardList,
    tone: "text-chart-2",
  },
  {
    prompt: "What are the hostel rules and timings?",
    icon: Home,
    tone: "text-chart-4",
  },
  {
    prompt: "What scholarships are available?",
    icon: Award,
    tone: "text-chart-3",
  },
] as const

const FACULTY_STARTER_PROMPTS = [
  {
    prompt: "What is the consultancy policy?",
    icon: Landmark,
    tone: "text-chart-1",
  },
  {
    prompt: "How do I apply for a seed grant?",
    icon: Award,
    tone: "text-chart-3",
  },
  {
    prompt: "Where can I find the course file template?",
    icon: FileText,
    tone: "text-chart-2",
  },
  {
    prompt: "What is the faculty leave policy?",
    icon: CalendarDays,
    tone: "text-chart-4",
  },
] as const

const STUDENT_QUICK_LINKS = [
  { label: "Check timetable", href: "/dashboard", icon: CalendarDays },
  { label: "Set study goals", href: "/dashboard?tab=goals", icon: Target },
  { label: "Book appointment", href: "/book?topic=appointment", icon: CalendarCheck },
  { label: "Campus events", href: "/dashboard?tab=events", icon: Compass },
] as const

function timeGreeting(date: Date): string {
  const hour = date.getHours()
  if (hour < 12) return "Good morning"
  if (hour < 17) return "Good afternoon"
  return "Good evening"
}

export function EmptyState({ onSelectPrompt, composer, userName, isFirstVisit = false, disabled = false }: EmptyStateProps) {
  const { data: session } = useSession()
  const [mounted, setMounted] = useState(false)
  useEffect(() => setMounted(true), [])

  const firstName = (userName || session?.user?.name || "").trim().split(" ")[0]
  const heading =
    mounted && firstName ? `${timeGreeting(new Date())}, ${firstName}` : "What can I help you find?"

  const role = session?.user?.role as string | undefined
  const isStudent = role === "student"
  const isFaculty =
    !!role && (role.startsWith("faculty") || role.startsWith("dean") || role === "registrar")
  const starterPrompts = isFaculty ? FACULTY_STARTER_PROMPTS : isStudent ? STUDENT_STARTER_PROMPTS : STARTER_PROMPTS

  return (
    <div className="chat-welcome mx-auto flex min-h-full w-full max-w-3xl flex-col justify-center py-6 sm:py-10">
      <div className="px-5 text-center">
        <WelcomeMark className="mb-5" />
        <h1 className="text-balance text-[1.75rem] font-semibold leading-[1.15] tracking-[-0.045em] text-aura-navy sm:text-[2.5rem]">
          {heading}
        </h1>
        <p className="mx-auto mt-2.5 max-w-lg text-pretty text-sm leading-relaxed text-aura-slate sm:text-base">
          {isStudent ? "Ask about your timetable, courses or campus life."
            : isFaculty ? "Find teaching resources, research grants and university policies."
            : "Ask about programs, admissions and life at DAU."}
        </p>
      </div>
      <div className="mt-5 sm:mt-7">{composer}</div>
      {isStudent && (
        <nav aria-label="Student shortcuts" className="mx-4 mt-2 flex flex-wrap justify-center gap-x-5">
          {STUDENT_QUICK_LINKS.map(({ label, href, icon: Icon }) => (
            <Link key={label} href={href} className="inline-flex min-h-10 items-center gap-2 text-sm font-medium text-aura-cobalt-hover hover:underline">
              <Icon className="size-4" />{label}
            </Link>
          ))}
        </nav>
      )}
      {isStudent || isFaculty ? <WelcomeTour scope={chatStorageScope(session?.user)} faculty={isFaculty} /> : null}
      <div className="mx-5 mt-4 empty:hidden sm:mx-7">
        <InstallPromptBanner inline firstTime={isFirstVisit} />
      </div>
      <section aria-label="Suggested questions" className="mx-5 mt-5 sm:mx-7 sm:mt-7">
        <h2 className="mb-1 text-sm font-semibold text-aura-slate">Try asking</h2>
        <div className="grid gap-x-7 sm:grid-cols-2">
          {starterPrompts.map(({ prompt, icon: Icon, tone }) => (
            <button key={prompt} type="button" disabled={disabled}
              onClick={() => onSelectPrompt(prompt)}
              className="group flex min-h-12 items-center gap-3 border-b border-aura-border py-3 text-left text-sm font-medium leading-snug text-aura-navy-soft transition-colors hover:text-aura-cobalt-hover disabled:opacity-50">
              <span className={`prompt-icon shrink-0 ${tone}`}>
                <Icon className="size-[18px]" />
              </span>
              <span className="flex-1">{prompt}</span>
              <ArrowUpRight className="size-4 shrink-0 text-aura-slate transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5" />
            </button>
          ))}
        </div>
      </section>
    </div>
  )
}
