"use client"

import { useEffect, useState } from "react"
import Link from "next/link"
import {
  ArrowUpRight,
  GraduationCap,
  Home,
  Award,
  ClipboardList,
  Landmark,
  FileText,
  Sparkles,
  CalendarDays,
  Target,
  CalendarCheck,
  Compass,
} from "lucide-react"
import { useSession } from "next-auth/react"
import { cn } from "@/lib/utils"
import { AnimatedBrandMark } from "@/components/ui/animated-brand-mark"
import { TextGenerateEffect } from "@/components/ui/text-generate-effect"

interface EmptyStateProps {
  onSelectPrompt: (text: string) => void
  userName?: string
  disabled?: boolean
}

const STARTER_PROMPTS = [
  {
    prompt: "What programs does DAU offer?",
    category: "Academics",
    icon: GraduationCap,
    iconWrap: "bg-[#EFF6FF] text-[#2563EB] ring-blue-200/80",
  },
  {
    prompt: "How do I apply for the next intake?",
    category: "Admissions",
    icon: ClipboardList,
    iconWrap: "bg-sky-50 text-sky-600 ring-sky-200/80",
  },
  {
    prompt: "Tell me about campus hostel facilities.",
    category: "Campus Life",
    icon: Home,
    iconWrap: "bg-emerald-50 text-[#059669] ring-emerald-200/80",
  },
  {
    prompt: "What scholarships are available?",
    category: "Financial Aid",
    icon: Award,
    iconWrap: "bg-indigo-50 text-indigo-600 ring-indigo-200/80",
  },
] as const

const FACULTY_STARTER_PROMPTS = [
  {
    prompt: "What is the consultancy policy?",
    category: "Policy",
    icon: Landmark,
    iconWrap: "bg-[#EFF6FF] text-[#2563EB] ring-blue-200/80",
  },
  {
    prompt: "How do I apply for a seed grant?",
    category: "Research",
    icon: Award,
    iconWrap: "bg-sky-50 text-sky-600 ring-sky-200/80",
  },
  {
    prompt: "Where can I find the course file template?",
    category: "Teaching",
    icon: FileText,
    iconWrap: "bg-emerald-50 text-[#059669] ring-emerald-200/80",
  },
] as const

const STUDENT_QUICK_LINKS = [
  { label: "Check timetable", href: "/dashboard", icon: CalendarDays },
  { label: "Set study goals", href: "/dashboard?tab=goals", icon: Target },
  { label: "Book appointment", href: "/dashboard?tab=appointments", icon: CalendarCheck },
  { label: "Campus events", href: "/dashboard?tab=events", icon: Compass },
] as const

function timeGreeting(date: Date): string {
  const hour = date.getHours()
  if (hour < 12) return "Good morning"
  if (hour < 17) return "Good afternoon"
  return "Good evening"
}

export function EmptyState({ onSelectPrompt, userName, disabled = false }: EmptyStateProps) {
  const { data: session } = useSession()
  const [mounted, setMounted] = useState(false)
  useEffect(() => setMounted(true), [])

  const firstName = (userName || session?.user?.name || "").trim().split(" ")[0]
  const heading =
    mounted && firstName ? `${timeGreeting(new Date())}, ${firstName}` : "How can I help you today?"

  const role = session?.user?.role as string | undefined
  const isStudent = role === "student"
  const isFaculty =
    !!role && (role.startsWith("faculty") || role.startsWith("dean") || role === "registrar")
  const starterPrompts = isFaculty ? FACULTY_STARTER_PROMPTS : STARTER_PROMPTS

  return (
    <div className="w-full max-w-3xl px-4 py-4 md:py-6 2xl:max-w-4xl">
      <div className="mb-5 flex flex-col items-center gap-2.5 text-center animate-in fade-in slide-in-from-bottom-2 duration-400">
        <AnimatedBrandMark className="size-12 md:size-14" />
        <span className="inline-flex items-center gap-1.5 rounded-full border border-blue-200/80 bg-[#EFF6FF] px-3 py-1 text-[11px] font-semibold text-[#1D4ED8]">
          <Sparkles className="size-3 text-[#2563EB]" />
          Dhirubhai Ambani University AI
        </span>
        <h1 className="text-balance text-[1.6rem] font-bold tracking-tight text-[#172554] md:text-[2.1rem]">
          <TextGenerateEffect key={heading} words={heading} className="text-[#172554]" />
        </h1>
        <p className="max-w-md text-sm text-[#64748B]">
          Ask about academic programs, timetables, campus policies, or schedule meetings across DAU.
        </p>

        {isStudent ? (
          <div className="mt-1 flex max-w-full flex-wrap items-center justify-center gap-2">
            {STUDENT_QUICK_LINKS.map(({ label, href, icon: Icon }) => (
              <Link
                key={label}
                href={href}
                className="inline-flex items-center gap-1.5 rounded-full border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-[#1E293B] shadow-2xs transition-all hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]"
              >
                <Icon className="size-3.5 text-[#2563EB]" />
                {label}
              </Link>
            ))}
          </div>
        ) : null}
      </div>

      <div className="mx-auto grid w-full grid-cols-1 gap-2.5 sm:grid-cols-2">
        {starterPrompts.map(({ prompt, category, icon: Icon, iconWrap }, index) => (
          <button
            key={prompt}
            type="button"
            disabled={disabled}
            onClick={() => onSelectPrompt(prompt)}
            style={{ animationDelay: `${100 + index * 50}ms` }}
            className={cn(
              "group flex items-center gap-3.5 rounded-2xl border border-[#E2E8F0] bg-white px-4 py-3.5 text-left shadow-[0_2px_10px_-4px_rgba(23,37,84,0.06)] transition-all duration-200",
              "hover:-translate-y-0.5 hover:border-[#93C5FD] hover:bg-[#FAFDFE] hover:shadow-[0_12px_28px_-14px_rgba(37,99,235,0.2)]",
              "active:translate-y-0 active:scale-[0.99]",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2563EB]/35",
              "animate-in fade-in slide-in-from-bottom-2 fill-mode-both duration-400",
              disabled && "pointer-events-none opacity-50",
            )}
          >
            <span
              className={cn(
                "inline-flex size-9 shrink-0 items-center justify-center rounded-xl ring-1 transition-transform duration-200 group-hover:scale-105",
                iconWrap,
              )}
            >
              <Icon className="size-4" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-[10px] font-semibold uppercase tracking-wider text-[#64748B]">
                {category}
              </span>
              <span className="mt-0.5 block text-sm font-medium leading-snug text-[#172554] transition-colors group-hover:text-[#1D4ED8]">
                {prompt}
              </span>
            </span>
            <ArrowUpRight className="size-4 shrink-0 text-[#94A3B8] transition-all duration-200 group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-[#2563EB]" />
          </button>
        ))}
      </div>
    </div>
  )
}
