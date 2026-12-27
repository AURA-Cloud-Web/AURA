/** The backend's own words when an admin has switched a feature off, or null for any other answer. */
export async function pausedFeatureResponse(res: Response): Promise<Response | null> {
  if (res.headers.get("X-Error-Code") !== "FEATURE_PAUSED") return null
  const body = (await res.json().catch(() => null)) as { detail?: unknown } | null
  const error = typeof body?.detail === "string" ? body.detail : "This is paused right now. Please try again later."
  return Response.json({ error }, { status: 403 })
}
