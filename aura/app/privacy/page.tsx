import type { Metadata } from "next"
import Link from "next/link"
import { BrandMark } from "@/components/ui/brand-mark"
import { ThemeToggle } from "@/components/ui/theme-toggle"
import { ArrowLeft, Calendar, Lock } from "lucide-react"

export const metadata: Metadata = {
  title: "Privacy Policy · AURA",
  description:
    "How AURA (Dhirubhai Ambani University AI Assistant) collects, uses, protects, and deletes account and Google Calendar data.",
}

export default function PrivacyPolicyPage() {
  return (
    <div className="min-h-screen bg-aura-canvas px-4 py-10 text-foreground sm:px-6 lg:px-8">
      <main id="main-content" className="mx-auto w-full max-w-3xl space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ThemeToggle />
            <Link
              href="/login"
              className="inline-flex items-center gap-2 rounded-xl border border-border bg-card px-4 py-2 text-xs font-semibold text-aura-navy-soft shadow-2xs transition-colors hover:border-aura-border-strong hover:text-aura-cobalt-hover"
            >
              <ArrowLeft className="size-3.5" /> Back to AURA
            </Link>
          </div>
          <div className="flex items-center gap-4 text-xs text-aura-slate">
            <Link href="/terms" className="font-medium text-aura-cobalt-hover underline">
              Terms of Service
            </Link>
            <time dateTime="2026-12-13" className="text-aura-slate">Updated 13 December 2026</time>
          </div>
        </div>

        <header className="space-y-3">
          <div className="inline-flex items-center gap-2 rounded-full border border-blue-200 bg-accent px-3 py-1 text-xs font-semibold text-aura-cobalt-hover">
            <BrandMark className="size-5" />
            AURA · Dhirubhai Ambani University (DAU)
          </div>
          <h1 className="text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
            Privacy Policy
          </h1>
          <p className="text-sm leading-relaxed text-aura-slate sm:text-base">
            This Privacy Policy explains how AURA collects, uses, stores, and protects
            information when you use the AURA web application at{" "}
            <span className="font-medium text-foreground">aura-dau-web.vercel.app</span>, including
            optional Google Calendar integration.
          </p>
        </header>

        <section className="space-y-3 rounded-2xl border border-border bg-card p-6 shadow-xs">
          <h2 className="text-lg font-bold text-foreground">
            1. Information We Collect
          </h2>
          <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-aura-navy-soft">
            <li>
              <strong className="text-foreground">Institutional Sign-In Data:</strong>{" "}
              When you sign in with Google Workspace (<code className="rounded bg-aura-surface-muted px-1.5 py-0.5 text-aura-cobalt-hover">@dau.ac.in</code>),
              we receive your institutional email address, display name, and university
              role/cohort mapping (student, faculty, or admin) to personalize timetables,
              course context, and scheduling permissions.
            </li>
            <li>
              <strong className="text-foreground">Guest Mode:</strong> Anonymous guests can
              ask public campus questions without signing in; no Google account or personal
              timetable data is collected.
            </li>
            <li>
              <strong className="text-foreground">Chat, Study Goals &amp; Bookings:</strong>{" "}
              Messages, study-goal preferences, faculty office-hour availability rules, and
              appointment bookings you create in AURA are stored in our PostgreSQL database
              so your sessions and schedules persist across devices.
            </li>
            <li>
              <strong className="text-foreground">Optional User API Keys (BYOK):</strong>{" "}
              If you save your own Gemini or Groq API key in Settings, it is encrypted at
              rest before storage and used solely to fulfill your own chat requests.
            </li>
          </ul>
        </section>

        <section className="space-y-3 rounded-2xl border border-border bg-card p-6 shadow-xs">
          <h2 className="flex items-center gap-2 text-lg font-bold text-foreground">
            <Calendar className="size-5 text-aura-cobalt" />
            2. Google Calendar Data &amp; Limited Use Disclosure
          </h2>
          <p className="text-sm leading-relaxed text-aura-navy-soft">
            Connecting Google Calendar is strictly optional and initiated only when you
            explicitly click <strong className="text-foreground">Connect Google Calendar</strong>{" "}
            in Settings. Depending on your role and choice, AURA requests:
          </p>
          <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-aura-navy-soft">
            <li>
              <code className="rounded bg-aura-surface-muted px-1.5 py-0.5 text-aura-cobalt-hover">calendar.readonly</code> /{" "}
              <code className="rounded bg-aura-surface-muted px-1.5 py-0.5 text-aura-cobalt-hover">calendar.freebusy</code>: Used to read
              busy/free time intervals so AURA can avoid scheduling conflicts when proposing
              study sessions, faculty office-hour slots, or group meetings.
            </li>
            <li>
              <code className="rounded bg-aura-surface-muted px-1.5 py-0.5 text-aura-cobalt-hover">calendar.events</code>: Used only when
              you choose to sync your class timetable, create confirmed study sessions, or
              write confirmed bookings/appointments to your own calendar. AURA enforces a{" "}
              <strong className="text-foreground">confirm-before-write</strong> gate and
              never creates, modifies, or deletes Google Calendar events without your
              explicit confirmation.
            </li>
            <li>
              <strong className="text-foreground">Cross-User Privacy:</strong> When
              checking common meeting availability with other university users, AURA
              projects external calendar events into opaque busy/free time spans only and
              never exposes private event titles, descriptions, or locations to other users.
            </li>
          </ul>
          <div className="rounded-xl border border-blue-200 bg-aura-surface-subtle p-4 text-xs leading-relaxed text-aura-navy-soft">
            <strong className="text-aura-cobalt-hover">Google API Services User Data Policy:</strong>{" "}
            AURA&apos;s use and transfer to any other app of information received from Google
            APIs will adhere to the{" "}
            <a
              href="https://developers.google.com/terms/api-services-user-data-policy"
              target="_blank"
              rel="noreferrer"
              className="font-medium text-aura-cobalt-hover underline"
            >
              Google API Services User Data Policy
            </a>
            , including the Limited Use requirements. AURA never sells Google user data,
            never uses it for advertising, and never uses your private calendar data to train
            generalized AI/ML models.
          </div>
        </section>

        <section className="space-y-3 rounded-2xl border border-border bg-card p-6 shadow-xs">
          <h2 className="flex items-center gap-2 text-lg font-bold text-foreground">
            <Lock className="size-5 text-aura-cobalt" />
            3. Data Storage, Security &amp; Retention
          </h2>
          <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-aura-navy-soft">
            <li>
              All Google Calendar OAuth access and refresh tokens are encrypted at rest
              using authenticated symmetric encryption (Fernet) and stored in access-controlled
              storage.
            </li>
            <li>
              Service-to-service calls between the Next.js frontend and FastAPI backend use
              short-lived signed internal JWTs; Google OAuth refresh tokens are never exposed
              to browsers or AI prompts.
            </li>
            <li>
              You may revoke AURA&apos;s Google Calendar access at any time from{" "}
              <strong className="text-foreground">Settings → Calendar → Disconnect</strong>{" "}
              (which revokes the OAuth token with Google and deletes stored tokens) or from
              your{" "}
              <a
                href="https://myaccount.google.com/permissions"
                target="_blank"
                rel="noreferrer"
                className="font-medium text-aura-cobalt-hover underline"
              >
                Google Account Permissions
              </a>{" "}
              page.
            </li>
          </ul>
        </section>

        <section className="space-y-3 rounded-2xl border border-border bg-card p-6 shadow-xs">
          <h2 className="text-lg font-bold text-foreground">
            4. Data Deletion &amp; Contact
          </h2>
          <p className="text-sm leading-relaxed text-aura-navy-soft">
            You can delete your chat threads, clear saved API keys, or disconnect your
            Google Calendar directly inside AURA. For account data deletion requests or
            privacy questions, contact the AURA administration team at{" "}
            <a
              href="mailto:aura-admin@dau.ac.in"
              className="font-semibold text-aura-cobalt-hover underline"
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
