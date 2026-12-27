import type { Instrumentation } from "next"

/** Errors in pages and API routes on the server. Next.js calls this for each one it catches. */
export const onRequestError: Instrumentation.onRequestError = async (error, _request, context) => {
  if (process.env.NODE_ENV !== "production") return
  const { sendErrorReport } = await import("@/lib/api/error-reports")
  await sendErrorReport({
    source: "site",
    kind: error instanceof Error ? error.name : "Error",
    message: error instanceof Error ? error.message : String(error),
    // The route's template, never the address that was asked for.
    location: `${context.routePath} (${context.routeType})`,
    stack: error instanceof Error ? (error.stack ?? "") : "",
  })
}
