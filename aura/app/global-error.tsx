"use client"

import { useEffect } from "react"

/** Replaces the whole document when the root layout fails, so it brings its own styles. */
export default function GlobalError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    window.reportError(error)
  }, [error])

  return (
    <html lang="en">
      <body style={{ colorScheme: "light dark", fontFamily: "system-ui, sans-serif", display: "grid", placeItems: "center", minHeight: "100dvh", margin: 0, textAlign: "center" }}>
        <main role="alert" style={{ padding: 24 }}>
          <title>AURA didn&apos;t load</title>
          <h1 style={{ fontSize: 20 }}>AURA didn&apos;t load</h1>
          <p>Something went wrong on our side, and the team has been told.</p>
          <button type="button" onClick={() => retry()} style={{ font: "inherit", padding: "10px 18px" }}>
            Try again
          </button>
        </main>
      </body>
    </html>
  )
}
