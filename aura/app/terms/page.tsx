import type { Metadata } from "next"
import Link from "next/link"
import { LegalPage } from "@/components/ui/legal-page"

export const metadata: Metadata = {
  title: "Terms of Service · AURA",
  description:
    "Terms of Service governing access to AURA, the AI campus assistant for Dhirubhai Ambani University (DAU).",
}

export default function TermsOfServicePage() {
  return (
    <LegalPage
      title="Terms of Service"
      updated={{ iso: "2026-12-13", label: "13 December 2026" }}
      other={{ href: "/privacy", label: "Privacy Policy" }}
      intro={
        <>
          By accessing or using AURA (<span className="font-medium text-foreground">aura-dau-web.vercel.app</span>),
          you agree to these Terms of Service and our{" "}
          <Link href="/privacy" className="font-medium text-aura-cobalt-hover underline">
            Privacy Policy
          </Link>
          .
        </>
      }
    >
      <section className="space-y-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">
          1. Eligibility &amp; Accounts
        </h2>
        <p className="text-base leading-relaxed text-aura-navy-soft">
          Personalized AURA features (timetables, study goals, office-hour bookings,
          and Google Calendar sync) require an authorized{" "}
          <code className="rounded bg-aura-surface-muted px-1.5 py-0.5 text-aura-cobalt-hover">@dau.ac.in</code> Google Workspace account.
          Guest mode is provided for general public inquiries about university programmes,
          admissions, and campus life. You are responsible for activity performed under
          your signed-in session.
        </p>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">
          2. Acceptable Use
        </h2>
        <ul className="list-disc space-y-2 pl-5 text-base leading-relaxed text-aura-navy-soft">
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

      <section className="space-y-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">
          3. AI Responses &amp; Official University Information
        </h2>
        <p className="text-base leading-relaxed text-aura-navy-soft">
          AURA answers questions using grounded university documents and displays
          citations when available. However, AI-generated summaries may occasionally be
          incomplete or outdated; always verify critical academic regulations,
          examination schedules, and fee deadlines against official DAU circulars and
          academic office notices.
        </p>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">
          4. Google Calendar Integration
        </h2>
        <p className="text-base leading-relaxed text-aura-navy-soft">
          If you connect your Google Calendar, you authorize AURA to read availability or
          manage AURA-created timetable, study-goal, and confirmed booking events solely
          at your direction. You can disconnect your calendar and revoke access at any
          time in Settings.
        </p>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">
          5. Availability, Changes &amp; Contact
        </h2>
        <p className="text-base leading-relaxed text-aura-navy-soft">
          AURA is provided on an &ldquo;as is&rdquo; and &ldquo;as available&rdquo; basis
          and may be updated, rate-limited, or temporarily unavailable during maintenance.
          Questions or issues regarding these terms can be sent to{" "}
          <a
            href="mailto:aura-admin@dau.ac.in"
            className="font-semibold text-aura-cobalt-hover underline"
          >
            aura-admin@dau.ac.in
          </a>
          .
        </p>
      </section>
    </LegalPage>
  )
}
