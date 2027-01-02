"use client"

import { useEffect, useState, Suspense } from "react"
import Link from "next/link"
import { signIn } from "next-auth/react"
import { useSearchParams } from "next/navigation"
import {
  Loader2,
  GraduationCap,
  BookOpen,
  AlertCircle,
  Shield,
  Smartphone,
} from "lucide-react"
import { ThemeToggle } from "@/components/ui/theme-toggle"
import { WelcomeMark } from "@/components/ui/welcome-mark"
import { InstallAppDialog } from "@/components/features/chat-ui/InstallPromptBanner"
import { usePWAInstall } from "@/hooks/use-pwa-install"
import { toastError } from "@/lib/toast"

function GoogleIcon({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 48 48" aria-hidden="true">
      <path
        fill="#EA4335"
        d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"
      />
      <path
        fill="#4285F4"
        d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"
      />
      <path
        fill="#FBBC05"
        d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"
      />
      <path
        fill="#34A853"
        d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"
      />
    </svg>
  )
}

const CHECK_AGAIN_MS = 4_000
// A sleeping server needs about a minute, and then runs its start-up steps.
const GIVE_UP_AFTER_MS = 180_000
const RETRIED_KEY = "aura-sign-in-retried-at"

type ServerState = "starting" | "ready" | "signing-in" | "unreachable"

/**
 * Asks for the server when the page opens, which also starts it, until it answers.
 * With `signInAgain`, a sign-in that failed because of the server is then repeated.
 */
function useServer(signInAgain: boolean): ServerState {
  const [state, setState] = useState<ServerState>("starting")
  useEffect(() => {
    const since = Date.now()
    let timer: ReturnType<typeof setTimeout> | undefined
    let stopped = false
    const check = async () => {
      const ready = await fetch("/api/auth/ready", { cache: "no-store" }).then((res) => res.ok, () => false)
      if (stopped) return
      if (ready) {
        const again = signInAgain && mayRetrySignIn()
        setState(again ? "signing-in" : "ready")
        if (again) await signIn("google", { callbackUrl: "/" }).catch(() => setState("ready"))
      } else if (Date.now() - since > GIVE_UP_AFTER_MS) setState("unreachable")
      else timer = setTimeout(check, CHECK_AGAIN_MS)
    }
    void check()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [signInAgain])
  return state
}

/** True once every five minutes, so a server that keeps failing is not retried in a circle. */
function mayRetrySignIn(): boolean {
  try {
    if (Date.now() - Number(sessionStorage.getItem(RETRIED_KEY)) < 5 * 60_000) return false
    sessionStorage.setItem(RETRIED_KEY, String(Date.now()))
    return true
  } catch {
    return false
  }
}

function LoginInstallCallout() {
  const { canInstall, isInstalled, installing, promptInstall } = usePWAInstall()
  const [guideOpen, setGuideOpen] = useState(false)

  if (isInstalled) return null

  return (
    <>
      <div className="mt-6 flex items-center justify-between gap-3 rounded-xl border border-border bg-card/70 px-3.5 py-2.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <Smartphone className="size-4 shrink-0 text-aura-cobalt" aria-hidden="true" />
          <p className="truncate text-xs font-medium text-aura-navy-soft">
            Use AURA as an app
          </p>
        </div>
        <button
          type="button"
          disabled={installing}
          onClick={() => {
            if (canInstall) {
              void promptInstall()
            } else {
              setGuideOpen(true)
            }
          }}
          className="shrink-0 rounded-lg border border-aura-cobalt/25 bg-accent/65 px-2.5 py-1.5 text-xs font-semibold text-aura-cobalt-hover transition-colors hover:bg-accent disabled:opacity-60"
        >
          {canInstall ? (installing ? "Installing…" : "Install app") : "How to install"}
        </button>
      </div>
      <InstallAppDialog open={guideOpen} onClose={() => setGuideOpen(false)} />
    </>
  )
}

function LoginCard() {
  const [loading, setLoading] = useState<
    "guest" | "google" | "demo-student" | "demo-faculty" | "demo-admin" | null
  >(null)
  const searchParams = useSearchParams()
  const errorParam = searchParams.get("error")

  let errorMsg: string | null = null
  if (errorParam === "IdentityConflict") {
    errorMsg = "Your university ID is already linked to another email. Contact an administrator to verify your account."
  } else if (errorParam === "NotRegistered") {
    errorMsg = "Your DAU account is not registered in AURA. Contact the administrator."
  } else if (errorParam === "ProgrammeUnmapped") {
    errorMsg =
      "Your programme could not be mapped from your student ID. Contact the administrator or continue as a guest."
  } else if (errorParam === "DomainNotAllowed") {
    errorMsg = "Sign in requires an official @dau.ac.in email address."
  } else if (errorParam && errorParam !== "ServerError") {
    errorMsg = "Authentication failed. Please try again."
  }

  const server = useServer(errorParam === "ServerError")
  if (errorParam === "ServerError") {
    if (server === "unreachable") errorMsg = "AURA is not answering. Your account is fine. Please try again later."
    else if (server === "ready") errorMsg = "AURA could not finish signing you in. Your account is fine. Please try again."
  }
  const waiting = errorParam === "ServerError" && !errorMsg

  const handleGoogleSignIn = async () => {
    setLoading("google")
    try {
      await signIn("google", { callbackUrl: "/" })
    } catch {
      toastError("Could not start Google sign-in. Please try again.")
      setLoading(null)
    }
  }

  const handleDemoSignIn = async (role: "student" | "faculty" | "admin") => {
    const email =
      role === "student"
        ? "demo.student@dau.ac.in"
        : role === "faculty"
          ? "demo.faculty@dau.ac.in"
          : "demo.admin@dau.ac.in"
    const password = window.prompt(`Enter dev password for ${email}:`)
    if (!password) return
    setLoading(`demo-${role}`)

    try {
      const res = await signIn("credentials", {
        email,
        password,
        redirect: false,
        callbackUrl: "/",
      })
      if (res?.ok) {
        window.location.href = "/"
      } else {
        setLoading(null)
        toastError(`Demo login failed: ${res?.error || "Unknown error"}`)
      }
    } catch {
      setLoading(null)
      toastError("Network error during demo login")
    }
  }

  return (
    <div className="w-full">
      {waiting && (
        <div role="status" className="mb-4 flex items-start gap-2.5 rounded-xl bg-accent px-4 py-3 text-sm text-accent-foreground">
          <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin" />
          <span>AURA is starting, which takes about a minute. You will be signed in as soon as it is ready.</span>
        </div>
      )}
      {errorMsg && (
        <div
          role="alert"
          className="mb-4 flex items-start gap-2.5 rounded-xl bg-red-50 px-4 py-3 text-sm text-destructive"
        >
          <AlertCircle className="mt-0.5 size-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      <button
        type="button"
        onClick={handleGoogleSignIn}
        disabled={loading !== null}
        className="flex min-h-12 w-full cursor-pointer items-center justify-center gap-2.5 rounded-xl bg-primary px-4 text-base font-semibold text-primary-foreground transition-colors hover:bg-action-hover disabled:opacity-60"
      >
        {loading === "google" ? (
          <Loader2 className="size-4 animate-spin" />
        ) : (
          <span className="inline-flex size-5 items-center justify-center rounded-full bg-white p-0.5">
            <GoogleIcon className="size-3.5" />
          </span>
        )}
        Continue with your DAU account
      </button>

      <p className="mb-6 mt-2 text-center text-sm text-aura-slate">Google opens next. Use your @dau.ac.in email.</p>

      <button
        type="button"
        onClick={() => {
          setLoading("guest")
          window.location.href = "/api/auth/guest"
        }}
        disabled={loading !== null}
        className="flex min-h-12 w-full items-center justify-center rounded-xl border border-input bg-card px-4 text-base font-medium text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-accent-foreground disabled:opacity-60"
      >
        {loading === "guest" ? "Opening chat…" : "Continue as guest"}
      </button>
      <p className="mt-2 text-balance text-center text-sm text-aura-slate">
        Guests can ask about admissions, programs and campus life.
      </p>

      <LoginInstallCallout />

      {process.env.NODE_ENV === "development" && (
        <div className="mt-5 border-t border-border pt-4">
          <p className="mb-2 text-center text-2xs font-semibold text-quiet">
            Development accounts
          </p>
          <div className="grid grid-cols-3 gap-2">
            <button
              type="button"
              onClick={() => handleDemoSignIn("student")}
              disabled={loading !== null}
              className="flex h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-border bg-aura-surface-subtle px-2 text-xs font-medium text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover disabled:opacity-60"
            >
              {loading === "demo-student" ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <GraduationCap className="size-3.5 text-aura-cobalt" />
              )}
              Student
            </button>
            <button
              type="button"
              onClick={() => handleDemoSignIn("faculty")}
              disabled={loading !== null}
              className="flex h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-border bg-aura-surface-subtle px-2 text-xs font-medium text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover disabled:opacity-60"
            >
              {loading === "demo-faculty" ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <BookOpen className="size-3.5 text-aura-cobalt text-chart-2" />
              )}
              Faculty
            </button>
            <button
              type="button"
              onClick={() => handleDemoSignIn("admin")}
              disabled={loading !== null}
              className="flex h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-border bg-aura-surface-subtle px-2 text-xs font-medium text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover disabled:opacity-60"
            >
              {loading === "demo-admin" ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <Shield className="size-3.5 text-aura-cobalt text-chart-3" />
              )}
              Admin
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

export default function LoginPage() {
  return (
    <main id="main-content" className="flex min-h-dvh flex-col items-center justify-center bg-background px-5 py-12">
      <div className="absolute right-3 top-3 sm:right-5 sm:top-5"><ThemeToggle /></div>
      <WelcomeMark className="w-full" />
      <h1 className="mt-6 text-balance text-center text-3xl font-semibold tracking-[-0.035em] text-foreground sm:text-4xl">
        Sign in to AURA
      </h1>
      <p className="mt-2 max-w-sm text-pretty text-center text-base text-aura-slate">
        Your timetable, meetings and answers about Dhirubhai Ambani University.
      </p>
      <div className="mt-8 w-full max-w-sm">
        <Suspense fallback={<div className="grid h-60 place-items-center" role="status">Loading sign-in…</div>}>
          <LoginCard />
        </Suspense>
      </div>
      <footer className="mt-8 flex items-center gap-6 text-sm text-aura-slate">
        <Link href="/privacy" className="py-2 hover:text-foreground hover:underline">Privacy</Link>
        <Link href="/terms" className="py-2 hover:text-foreground hover:underline">Terms</Link>
      </footer>
    </main>
  )
}
