/** The same AURA policy text appears on the public policy route and in Settings. */
export function PrivacyPolicyContent() {
  return (
    <div className="space-y-10">
      <section className="space-y-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">
          1. Information We Collect
        </h2>
        <ul className="list-disc space-y-2 pl-5 text-base leading-relaxed text-aura-navy-soft">
          <li>
            <strong className="text-foreground">Institutional Sign-In Data:</strong>{" "}
            When you sign in with Google Workspace (<code className="rounded bg-aura-surface-muted px-1.5 py-0.5 text-aura-cobalt-hover">@dau.ac.in</code>),
            we receive your institutional email address and display name. AURA resolves
            your university role and cohort from its institutional identity mapping to
            personalize timetables, course context, and scheduling permissions.
            While you are signed in, it also keeps the kind of browser and device, such as
            &quot;Chrome on Windows&quot;, and when it was last used, so you can see where you are signed
            in and sign a device out. That is deleted about a month after its last use.
          </li>
          <li>
            <strong className="text-foreground">Guest Mode:</strong> Anonymous guests can
            ask public campus questions without signing in; no Google account or personal
            timetable data is collected.
          </li>
          <li>
            <strong className="text-foreground">Chat, Study Goals &amp; Bookings:</strong>{" "}
            For signed-in users, chat history, the name and interests you add to your AURA
            profile, study-goal preferences, faculty office-hour
            availability rules, and appointment bookings you create in AURA can be stored
            so your sessions and schedules persist across devices. Questions and relevant
            retrieved context are sent to the configured AI provider to generate answers.
          </li>
          <li>
            <strong className="text-foreground">Diagnostics &amp; Bug Reports:</strong>{" "}
            AURA records query text, an answer preview, account or guest identifier, sources,
            and timing information so authorized administrators can investigate failures.
            Queries classified as personal data have their text and answer preview redacted
            in these traces. These records are separate from chat history and are not
            removed when you delete a chat. They are deleted after a configurable period
            (90 days by default). If you submit a bug report, its description
            and any screenshot you attach are available to authorized administrators
            for review.
          </li>
          <li>
            <strong className="text-foreground">Campus Pulse.</strong> If you contribute, AURA stores
            your review, ratings or issue report alongside a pseudonymous identifier derived from
            your sign-in email. Students can read published feedback. Guests can see summaries
            and ratings. Avoid identifying details in your text. Draft reviews expire after five
            minutes. Published records can outlive your chat and have no fixed deletion date.
            Contact the team below to request removal.
          </li>
          <li>
            <strong className="text-foreground">Class reminders.</strong> If you enable push
            notifications, AURA stores a browser subscription endpoint, device information and
            delivery keys. Turn reminders off on the device to unsubscribe.
          </li>
          <li>
            <strong className="text-foreground">Automatic error reports.</strong> AURA records
            filtered error messages, code locations, stack traces and occurrence counts to diagnose
            faults. Reports are pruned after 30 days without another occurrence or sooner when
            storage limits apply. Deleting chats does not remove these reports.
          </li>
          <li>
            <strong className="text-foreground">Optional User API Keys (BYOK):</strong>{" "}
            If you save your own Gemini or Groq API key in Settings, it is encrypted at
            rest before storage and used solely to fulfill your own chat requests.
          </li>
        </ul>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">
          2. Google Calendar Data &amp; Limited Use Disclosure
        </h2>
        <p className="text-base leading-relaxed text-aura-navy-soft">
          Connecting Google Calendar is optional and starts when you choose to connect
          your account in Settings or from a calendar prompt in chat. Depending on your
          role and choice, AURA requests:
        </p>
        <ul className="list-disc space-y-2 pl-5 text-base leading-relaxed text-aura-navy-soft">
          <li>
            <code className="rounded bg-aura-surface-muted px-1.5 py-0.5 text-aura-cobalt-hover">calendar.readonly</code>: Used to read
            calendar availability so AURA can avoid scheduling conflicts when proposing
            faculty office-hour slots or group meetings.
          </li>
          <li>
            <code className="rounded bg-aura-surface-muted px-1.5 py-0.5 text-aura-cobalt-hover">calendar.events</code>: Used when
            you connect as a student to sync your class timetable or choose to create
            study sessions and confirmed bookings on your calendar. The first timetable
            sync starts automatically after a successful student connection; later
            timetable syncs can update or remove AURA-managed timetable events.
          </li>
          <li>
            <strong className="text-foreground">Cross-User Privacy:</strong> When
            checking common meeting availability with other university users, AURA
            projects external calendar events into opaque busy/free time spans only and
            never exposes private event titles, descriptions, or locations to other users.
          </li>
        </ul>
        <div className="rounded-xl bg-muted p-4 text-sm leading-relaxed text-aura-navy-soft">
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

      <section className="space-y-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">
          3. Data Storage, Security &amp; Retention
        </h2>
        <ul className="list-disc space-y-2 pl-5 text-base leading-relaxed text-aura-navy-soft">
          <li>
            Google Calendar access and refresh tokens and a Google account identifier used to prevent calendar mix-ups are encrypted at rest
            using authenticated symmetric encryption (Fernet) and stored in access-controlled
            storage.
          </li>
          <li>
            Service-to-service calls between the Next.js frontend and FastAPI backend use
            short-lived signed internal JWTs; Google OAuth refresh tokens are never exposed
            to browsers or AI prompts.
          </li>
          <li>
            Saved chat history and conversational memory are separate. Conversational memory
            expires after a configurable period (90 days by default). Deleting a saved
            chat, or all of them with <strong className="text-foreground">Delete all chats</strong>, also
            requests deletion of its associated memory; AURA shows an error if
            that memory cannot be cleared.
          </li>
          <li>
            You may revoke AURA&apos;s Google Calendar access at any time from{" "}
            <strong className="text-foreground">Settings → Calendar → Disconnect</strong>{" "}
            (which deletes AURA&apos;s stored tokens and attempts to revoke the Google token) or from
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

      <section className="space-y-3">
        <h2 className="text-lg font-semibold tracking-tight text-foreground">
          4. Data Deletion &amp; Contact
        </h2>
        <p className="text-base leading-relaxed text-aura-navy-soft">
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
    </div>
  )
}
