import { backendUrl } from "@/lib/api/backend"
import { requireInternalResolveSecret } from "@/lib/auth/secrets"

export interface ErrorReport {
  source: "site" | "browser"
  kind: string
  message: string
  location: string
  stack: string
}

/**
 * Hands an error to the backend, which cleans and groups it
 * (server/api/error_tracking.py). Never throws: reporting a failure must not cause one.
 */
export async function sendErrorReport(report: ErrorReport): Promise<void> {
  try {
    await fetch(backendUrl("/internal/errors"), {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Internal-Secret": requireInternalResolveSecret() },
      body: JSON.stringify({
        source: report.source,
        kind: report.kind.slice(0, 200) || "Error",
        message: report.message.slice(0, 2000),
        location: report.location.slice(0, 300),
        stack: report.stack.slice(0, 8000),
      }),
      signal: AbortSignal.timeout(5_000),
    })
  } catch (err) {
    console.warn("[errors] report not sent:", err instanceof Error ? err.name : "error")
  }
}
