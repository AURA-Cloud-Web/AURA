import type { Metadata } from "next"
import Link from "next/link"
import { ArrowLeft, Calendar, Lock, ShieldCheck } from "lucide-react"

export const metadata: Metadata = {
  title: "Privacy Policy · AURA",
  description:
    "How AURA (Dhirubhai Ambani University AI Assistant) collects, uses, protects, and deletes account and Google Calendar data.",
}

export default function PrivacyPolicyPage() {
  return (
    <div className="relative min-h-screen bg-theme-black px-4 py-10 text-neutral-100 sm:px-6 lg:px-8">
      <div className="pointer-events-none absolute inset-0 overflow-hidden">
        <div className="absolute inset-0 bg-[linear-gradient(to_right,rgba(255,255,255,0.025)_1px,transparent_1px),linear-gradient(to_bottom,rgba(255,255,255,0.025)_1px,transparent_1px)] bg-[size:24px_24px]" />
        <div className="absolute -left-32 -top-32 size-96 rounded-full bg-theme-red/10 blur-3xl" />
        <div className="absolute -bottom-32 -right-32 size-96 rounded-full bg-theme-yellow/10 blur-3xl" />
      </div>

      <main
        id="main-content"
        className="relative z-10 mx-auto w-full max-w-3xl space-y-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Link
            href="/login"
            className="inline-flex items-center gap-2 rounded-xl border border-theme-gray-light bg-theme-gray px-4 py-2 text-xs font-semibold text-neutral-300 transition-colors hover:text-white"
          >
            <ArrowLeft className="size-3.5" /> Back to AURA
          </Link>
          <div className="flex items-center gap-4 text-xs text-neutral-400">
            <Link href="/terms" className="underline hover:text-white">
              Terms of Service
            </Link>
            <span className="font-mono text-neutral-500">LAST UPDATED: 2026-12-13</span>
          </div>
        </div>

        <header className="space-y-3">
          <div className="inline-flex items-center gap-2 rounded-full border border-theme-gray-light bg-theme-gray/80 px-3 py-1 text-xs text-neutral-300">
            <ShieldCheck className="size-3.5 text-theme-yellow" />
            AURA · Dhirubhai Ambani University (DAU)
          </div>
          <h1 className="text-3xl font-black tracking-tight text-neutral-100 sm:text-4xl">
            Privacy Policy
          </h1>
          <p className="text-sm leading-relaxed text-neutral-400 sm:text-base">
            This Privacy Policy explains how AURA collects, uses, stores, and protects
            information when you use the AURA web application at{" "}
            <span className="text-neutral-200">aura-dau-web.vercel.app</span>, including
            optional Google Calendar integration.
          </p>
        </header>

        <section className="space-y-3 rounded-2xl border border-theme-gray-light bg-theme-gray/60 p-6 backdrop-blur-xl">
          <h2 className="text-lg font-bold text-neutral-100">
            1. Information We Collect
          </h2>
          <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-neutral-300">
            <li>
              <strong className="text-neutral-100">Institutional Sign-In Data:</strong>{" "}
              When you sign in with Google Workspace (<code className="text-theme-yellow">@dau.ac.in</code>),
              we receive your institutional email address, display name, and university
              role/cohort mapping (student, faculty, or admin) to personalize timetables,
              course context, and scheduling permissions.
            </li>
            <li>
              <strong className="text-neutral-100">Guest Mode:</strong> Anonymous guests can
              ask public campus questions without signing in; no Google account or personal
              timetable data is collected.
            </li>
            <li>
              <strong className="text-neutral-100">Chat, Study Goals &amp; Bookings:</strong>{" "}
              Messages, study-goal preferences, faculty office-hour availability rules, and
              appointment bookings you create in AURA are stored in our PostgreSQL database
              so your sessions and schedules persist across devices.
            </li>
            <li>
              <strong className="text-neutral-100">Optional User API Keys (BYOK):</strong>{" "}
              If you save your own Gemini or Groq API key in Settings, it is encrypted at
              rest before storage and used solely to fulfill your own chat requests.
            </li>
          </ul>
        </section>

        <section className="space-y-3 rounded-2xl border border-theme-gray-light bg-theme-gray/60 p-6 backdrop-blur-xl">
          <h2 className="flex items-center gap-2 text-lg font-bold text-neutral-100">
            <Calendar className="size-5 text-theme-yellow" />
            2. Google Calendar Data &amp; Limited Use Disclosure
          </h2>
          <p className="text-sm leading-relaxed text-neutral-300">
            Connecting Google Calendar is strictly optional and initiated only when you
            explicitly click <strong className="text-neutral-100">Connect Google Calendar</strong>{" "}
            in Settings. Depending on your role and choice, AURA requests:
          </p>
          <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-neutral-300">
            <li>
              <code className="text-theme-yellow">calendar.readonly</code> /{" "}
              <code className="text-theme-yellow">calendar.freebusy</code>: Used to read
              busy/free time intervals so AURA can avoid scheduling conflicts when proposing
              study sessions, faculty office-hour slots, or group meetings.
            </li>
            <li>
              <code className="text-theme-yellow">calendar.events</code>: Used only when
              you choose to sync your class timetable, create confirmed study sessions, or
              write confirmed bookings/appointments to your own calendar. AURA enforces a{" "}
              <strong className="text-neutral-100">confirm-before-write</strong> gate and
              never creates, modifies, or deletes Google Calendar events without your
              explicit confirmation.
            </li>
            <li>
              <strong className="text-neutral-100">Cross-User Privacy:</strong> When
              checking common meeting availability with other university users, AURA
              projects external calendar events into opaque busy/free time spans only and
              never exposes private event titles, descriptions, or locations to other users.
            </li>
          </ul>
          <div className="rounded-xl border border-theme-yellow/25 bg-theme-yellow/5 p-4 text-xs leading-relaxed text-neutral-300">
            <strong className="text-theme-yellow">Google API Services User Data Policy:</strong>{" "}
            AURA&apos;s use and transfer to any other app of information received from Google
            APIs will adhere to the{" "}
            <a
              href="https://developers.google.com/terms/api-services-user-data-policy"
              target="_blank"
              rel="noreferrer"
              className="underline hover:text-white"
            >
              Google API Services User Data Policy
            </a>
            , including the Limited Use requirements. AURA never sells Google user data,
            never uses it for advertising, and never uses your private calendar data to train
            generalized AI/ML models.
          </div>
        </section>

        <section className="space-y-3 rounded-2xl border border-theme-gray-light bg-theme-gray/60 p-6 backdrop-blur-xl">
          <h2 className="flex items-center gap-2 text-lg font-bold text-neutral-100">
            <Lock className="size-5 text-theme-yellow" />
            3. Data Storage, Security &amp; Retention
          </h2>
          <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-neutral-300">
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
              <strong className="text-neutral-100">Settings → Calendar → Disconnect</strong>{" "}
              (which revokes the OAuth token with Google and deletes stored tokens) or from
              your{" "}
              <a
                href="https://myaccount.google.com/permissions"
                target="_blank"
                rel="noreferrer"
                className="underline hover:text-white"
              >
                Google Account Permissions
              </a>{" "}
              page.
            </li>
          </ul>
        </section>

        <section className="space-y-3 rounded-2xl border border-theme-gray-light bg-theme-gray/60 p-6 backdrop-blur-xl">
          <h2 className="text-lg font-bold text-neutral-100">
            4. Data Deletion &amp; Contact
          </h2>
          <p className="text-sm leading-relaxed text-neutral-300">
            You can delete your chat threads, clear saved API keys, or disconnect your
            Google Calendar directly inside AURA. For account data deletion requests or
            privacy questions, contact the AURA administration team at{" "}
            <a
              href="mailto:aura-admin@dau.ac.in"
              className="font-medium text-theme-yellow underline"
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
