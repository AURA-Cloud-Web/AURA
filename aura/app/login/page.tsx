"use client"

import { useState, Suspense } from "react"
import Link from "next/link"
import { signIn } from "next-auth/react"
import { useSearchParams } from "next/navigation"
import {
  Loader2,
  GraduationCap,
  BookOpen,
  AlertCircle,
  Shield,
} from "lucide-react"
import { BrandMark } from "@/components/ui/brand-mark"
import { ThemeToggle } from "@/components/ui/theme-toggle"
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

function LoginCard() {
  const [loading, setLoading] = useState<
    "guest" | "google" | "demo-student" | "demo-faculty" | "demo-admin" | null
  >(null)
  const searchParams = useSearchParams()
  const errorParam = searchParams.get("error")

  let errorMsg: string | null = null
  if (errorParam === "NotRegistered") {
    errorMsg = "Your DAU account is not registered in AURA. Contact the administrator."
  } else if (errorParam === "ProgrammeUnmapped") {
    errorMsg =
      "Your programme could not be mapped from your student ID. Contact the administrator or continue as a guest."
  } else if (errorParam === "DomainNotAllowed") {
    errorMsg = "Sign in requires an official @dau.ac.in email address."
  } else if (errorParam) {
    errorMsg = "Authentication failed. Please try again."
  }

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
    <div className="w-full rounded-2xl border border-aura-border bg-card p-5 shadow-composer sm:p-8">
      <div className="mb-5">
        <h1 className="text-2xl font-semibold tracking-tight text-aura-navy">Sign in</h1>
        <p className="mt-2 text-sm text-aura-slate">
          Use your <span className="font-mono font-medium text-aura-cobalt-hover">@dau.ac.in</span> Google
          account.
        </p>
      </div>

      {errorMsg && (
        <div
          role="alert"
          className="mb-4 flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 p-3 text-xs leading-relaxed text-destructive"
        >
          <AlertCircle className="mt-0.5 size-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      <button
        type="button"
        onClick={handleGoogleSignIn}
        disabled={loading !== null}
        className="flex min-h-12 w-full cursor-pointer items-center justify-center gap-2.5 rounded-xl bg-primary px-4 text-sm font-semibold text-primary-foreground shadow-sm transition-colors hover:bg-action-hover active:scale-[0.99] disabled:opacity-60"
      >
        {loading === "google" ? (
          <Loader2 className="size-4 animate-spin" />
        ) : (
          <span className="inline-flex size-5 items-center justify-center rounded-full bg-white p-0.5">
            <GoogleIcon className="size-3.5" />
          </span>
        )}
        Continue with Google Workspace
      </button>

      <div className="my-4 flex items-center gap-3 text-[11px] font-medium text-aura-slate">
        <div className="h-px flex-1 bg-border" />
        or
        <div className="h-px flex-1 bg-border" />
      </div>

      <button
        type="button"
        onClick={() => {
          setLoading("guest")
          window.location.href = "/api/auth/guest"
        }}
        disabled={loading !== null}
        className="flex min-h-12 w-full disabled:opacity-60 cursor-pointer items-center justify-center rounded-xl border border-accent-foreground/30 bg-accent px-4 text-sm font-medium text-accent-foreground transition-colors hover:border-accent-foreground hover:bg-blue-100 dark:hover:bg-accent-foreground/20"
      >
        {loading === "guest" ? "Opening chat…" : "Continue as Guest"}
      </button>
      <p className="mt-2 text-center text-xs leading-relaxed text-aura-slate">
        Guests can ask about public university information. Sign in for your timetable and settings.
      </p>

      {process.env.NODE_ENV === "development" && (
        <div className="mt-5 border-t border-border pt-4">
          <p className="mb-2 text-center text-[10px] font-semibold uppercase tracking-wider text-quiet">
            Dev Access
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
    <main id="main-content" className="flex min-h-dvh flex-col items-center justify-center bg-aura-canvas px-4 py-8">
      <div className="absolute right-3 top-3 sm:right-5 sm:top-5"><ThemeToggle /></div>
      <div className="w-full max-w-[27rem] space-y-7">
        <div className="text-center">
          <div className="flex items-center justify-center gap-3">
            <BrandMark className="size-12 sm:size-14" />
            <span className="text-3xl font-bold tracking-[-0.045em] text-aura-navy sm:text-4xl">AURA</span>
          </div>
          <p className="mt-4 text-xl font-semibold tracking-tight text-aura-navy">DAU AI Assistant</p>
          <p className="mt-1 text-sm text-aura-slate">Dhirubhai Ambani University</p>
        </div>
        <div>
          <Suspense fallback={<div className="grid h-80 place-items-center" role="status">Loading sign-in…</div>}>
            <LoginCard />
          </Suspense>
          <footer className="mt-5 flex flex-wrap items-center justify-center gap-5 text-sm text-aura-slate">
            <Link href="/privacy" className="py-2 hover:text-aura-cobalt-hover hover:underline">Privacy</Link>
            <Link href="/terms" className="py-2 hover:text-aura-cobalt-hover hover:underline">Terms</Link>
          </footer>
        </div>
      </div>
    </main>
  )
}
