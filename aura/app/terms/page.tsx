import type { Metadata } from "next"
import Link from "next/link"
import { ArrowLeft, FileText } from "lucide-react"

export const metadata: Metadata = {
  title: "Terms of Service · AURA",
  description:
    "Terms of Service governing access to AURA, the AI campus assistant for Dhirubhai Ambani University (DAU).",
}

export default function TermsOfServicePage() {
  return (
    <div className="min-h-screen bg-[#f5f8ff] px-4 py-10 text-[#0b1b3b] sm:px-6 lg:px-8">
      <main id="main-content" className="mx-auto w-full max-w-3xl space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Link
            href="/login"
            className="inline-flex items-center gap-2 rounded-xl border border-[#dce6f7] bg-white px-4 py-2 text-xs font-semibold text-[#243656] shadow-2xs transition-colors hover:border-[#bfd3f4] hover:text-[#1d4ed8]"
          >
            <ArrowLeft className="size-3.5" /> Back to AURA
          </Link>
          <div className="flex items-center gap-4 text-xs text-[#566a8f]">
            <Link href="/privacy" className="font-medium text-[#1d4ed8] underline">
              Privacy Policy
            </Link>
            <span className="font-mono text-[#64748b]">LAST UPDATED: 2026-12-13</span>
          </div>
        </div>

        <header className="space-y-3">
          <div className="inline-flex items-center gap-2 rounded-full border border-blue-200 bg-[#eff6ff] px-3 py-1 text-xs font-semibold text-[#1d4ed8]">
            <FileText className="size-3.5 text-[#2563eb]" />
            AURA · Dhirubhai Ambani University (DAU)
          </div>
          <h1 className="text-3xl font-bold tracking-tight text-[#0b1b3b] sm:text-4xl">
            Terms of Service
          </h1>
          <p className="text-sm leading-relaxed text-[#475d85] sm:text-base">
            By accessing or using AURA (<span className="font-medium text-[#0b1b3b]">aura-dau-web.vercel.app</span>),
            you agree to these Terms of Service and our{" "}
            <Link href="/privacy" className="font-medium text-[#1d4ed8] underline">
              Privacy Policy
            </Link>
            .
          </p>
        </header>

        <section className="space-y-3 rounded-2xl border border-[#dce6f7] bg-white p-6 shadow-xs">
          <h2 className="text-lg font-bold text-[#0b1b3b]">
            1. Eligibility &amp; Accounts
          </h2>
          <p className="text-sm leading-relaxed text-[#243656]">
            Personalized AURA features (timetables, study goals, office-hour bookings,
            and Google Calendar sync) require an authorized{" "}
            <code className="rounded bg-[#eff5ff] px-1.5 py-0.5 text-[#1d4ed8]">@dau.ac.in</code> Google Workspace account.
            Guest mode is provided for general public inquiries about university programmes,
            admissions, and campus life. You are responsible for activity performed under
            your signed-in session.
          </p>
        </section>

        <section className="space-y-3 rounded-2xl border border-[#dce6f7] bg-white p-6 shadow-xs">
          <h2 className="text-lg font-bold text-[#0b1b3b]">
            2. Acceptable Use
          </h2>
          <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-[#243656]">
            <li>
              Use AURA only for lawful academic, scheduling, and campus-information
              purposes.
            </li>
            <li>
              Do not attempt to bypass authentication, probe internal APIs, enumerate other
              users&apos; private schedules, spam booking requests, or circumvent rate
              limits.
            </li>
            <li>
              Moderated community content (such as Campus Pulse reviews) must remain
              respectful and accurate; administrators may hide or remove abusive content.
            </li>
          </ul>
        </section>

        <section className="space-y-3 rounded-2xl border border-[#dce6f7] bg-white p-6 shadow-xs">
          <h2 className="text-lg font-bold text-[#0b1b3b]">
            3. AI Responses &amp; Official University Information
          </h2>
          <p className="text-sm leading-relaxed text-[#243656]">
            AURA answers questions using grounded university documents and displays
            citations when available. However, AI-generated summaries may occasionally be
            incomplete or outdated; always verify critical academic regulations,
            examination schedules, and fee deadlines against official DAU circulars and
            academic office notices.
          </p>
        </section>

        <section className="space-y-3 rounded-2xl border border-[#dce6f7] bg-white p-6 shadow-xs">
          <h2 className="text-lg font-bold text-[#0b1b3b]">
            4. Google Calendar Integration
          </h2>
          <p className="text-sm leading-relaxed text-[#243656]">
            If you connect your Google Calendar, you authorize AURA to read availability or
            manage AURA-created timetable, study-goal, and confirmed booking events solely
            at your direction. You can disconnect your calendar and revoke access at any
            time in Settings.
          </p>
        </section>

        <section className="space-y-3 rounded-2xl border border-[#dce6f7] bg-white p-6 shadow-xs">
          <h2 className="text-lg font-bold text-[#0b1b3b]">
            5. Availability, Changes &amp; Contact
          </h2>
          <p className="text-sm leading-relaxed text-[#243656]">
            AURA is provided on an &ldquo;as is&rdquo; and &ldquo;as available&rdquo; basis
            and may be updated, rate-limited, or temporarily unavailable during maintenance.
            Questions or issues regarding these terms can be sent to{" "}
            <a
              href="mailto:aura-admin@dau.ac.in"
              className="font-semibold text-[#1d4ed8] underline"
            >
              aura-admin@dau.ac.in
            </a>
            .
          </p>
        </section>
      </main>
    </div>
  )
}
