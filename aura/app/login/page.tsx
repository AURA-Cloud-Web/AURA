"use client"

import { useState, Suspense, useEffect } from "react"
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
import { AnimatedBrandMark } from "@/components/ui/animated-brand-mark"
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
    "google" | "demo-student" | "demo-faculty" | "demo-admin" | null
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

  useEffect(() => {
    if (errorMsg) toastError(errorMsg)
  }, [errorMsg])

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
    <div className="w-full rounded-2xl border border-[#E2E8F0] bg-white p-6 shadow-[0_12px_36px_-16px_rgba(23,37,84,0.12)] sm:p-7">
      <div className="mb-5">
        <h1 className="text-lg font-semibold tracking-tight text-[#172554]">Sign in</h1>
        <p className="mt-1 text-xs text-[#64748B]">
          Use your <span className="font-mono font-medium text-[#1D4ED8]">@dau.ac.in</span> Google
          account.
        </p>
      </div>

      {errorMsg && (
        <div
          role="alert"
          className="mb-4 flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 p-3 text-xs leading-relaxed text-[#DC2626]"
        >
          <AlertCircle className="mt-0.5 size-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      <button
        type="button"
        onClick={handleGoogleSignIn}
        disabled={loading !== null}
        className="flex h-11 w-full cursor-pointer items-center justify-center gap-2.5 rounded-xl bg-[#2563EB] px-4 text-sm font-semibold text-white shadow-[0_6px_18px_-6px_rgba(37,99,235,0.5)] transition-all hover:bg-[#1D4ED8] active:scale-[0.99] disabled:opacity-60"
      >
        {loading === "google" ? (
          <Loader2 className="size-4 animate-spin" />
        ) : (
          <span className="inline-flex size-5 items-center justify-center rounded-full bg-white p-0.5">
            <GoogleIcon className="size-3.5" />
          </span>
        )}
        Continue with Google
      </button>

      <div className="my-4 flex items-center gap-3 text-[11px] font-medium text-[#94A3B8]">
        <div className="h-px flex-1 bg-[#E2E8F0]" />
        or
        <div className="h-px flex-1 bg-[#E2E8F0]" />
      </div>

      <button
        type="button"
        onClick={() => {
          window.location.href = "/api/auth/guest"
        }}
        className="flex h-10 w-full cursor-pointer items-center justify-center rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-4 text-sm font-medium text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8]"
      >
        Continue as Guest
      </button>
      <p className="mt-2 text-center text-[11px] text-[#64748B]">
        Public queries only. Sign in for timetable and settings.
      </p>

      {process.env.NODE_ENV === "development" && (
        <div className="mt-5 border-t border-[#E2E8F0] pt-4">
          <p className="mb-2 text-center text-[10px] font-semibold uppercase tracking-wider text-[#94A3B8]">
            Dev Access
          </p>
          <div className="grid grid-cols-3 gap-2">
            <button
              type="button"
              onClick={() => handleDemoSignIn("student")}
              disabled={loading !== null}
              className="flex h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-[#F7F9FC] px-2 text-xs font-medium text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8] disabled:opacity-60"
            >
              {loading === "demo-student" ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <GraduationCap className="size-3.5 text-[#2563EB]" />
              )}
              Student
            </button>
            <button
              type="button"
              onClick={() => handleDemoSignIn("faculty")}
              disabled={loading !== null}
              className="flex h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-[#F7F9FC] px-2 text-xs font-medium text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8] disabled:opacity-60"
            >
              {loading === "demo-faculty" ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <BookOpen className="size-3.5 text-[#2563EB]" />
              )}
              Faculty
            </button>
            <button
              type="button"
              onClick={() => handleDemoSignIn("admin")}
              disabled={loading !== null}
              className="flex h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-[#F7F9FC] px-2 text-xs font-medium text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8] disabled:opacity-60"
            >
              {loading === "demo-admin" ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <Shield className="size-3.5 text-[#2563EB]" />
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
    <div className="relative flex min-h-[100dvh] w-full flex-col items-center justify-center bg-[#F7F9FC] px-4 py-8 text-[#1E293B]">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top,rgba(37,99,235,0.07),transparent_55%)]"
      />

      <main
        id="main-content"
        className="relative z-10 flex w-full max-w-[400px] flex-col items-center"
      >
        {/* Institutional Identity Lockup */}
        <div className="mb-6 flex items-center gap-3">
          <AnimatedBrandMark className="size-10" />
          <div className="leading-tight">
            <span className="block text-xl font-bold tracking-tight text-[#172554]">AURA</span>
            <span className="block text-xs font-medium text-[#64748B]">
              Dhirubhai Ambani University
            </span>
          </div>
        </div>

        <Suspense
          fallback={
            <div className="flex w-full justify-center rounded-2xl border border-[#E2E8F0] bg-white p-10 shadow-xs">
              <Loader2 className="size-6 animate-spin text-[#2563EB]" />
            </div>
          }
        >
          <LoginCard />
        </Suspense>

        {/* Minimal Footer */}
        <footer className="mt-6 flex items-center gap-3 text-xs text-[#64748B]">
          <span>DAU · Gandhinagar</span>
          <span aria-hidden="true">·</span>
          <Link href="/privacy" className="transition-colors hover:text-[#1D4ED8] hover:underline">
            Privacy
          </Link>
          <span aria-hidden="true">·</span>
          <Link href="/terms" className="transition-colors hover:text-[#1D4ED8] hover:underline">
            Terms
          </Link>
        </footer>
      </main>
    </div>
  )
}
