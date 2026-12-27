/** Posts to one of the two-factor routes. Answers the body, or what to tell the person. */
export async function postTwoFactor<Body>(
  path: string,
  body?: unknown,
): Promise<{ ok: true; body: Body } | { ok: false; error: string }> {
  try {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body ?? {}),
    })
    const answer = await res.json().catch(() => null)
    if (res.ok) return { ok: true, body: answer as Body }
    return { ok: false, error: typeof answer?.error === "string" ? answer.error : "Something went wrong. Please try again." }
  } catch {
    return { ok: false, error: "Could not reach the server. Please try again." }
  }
}
