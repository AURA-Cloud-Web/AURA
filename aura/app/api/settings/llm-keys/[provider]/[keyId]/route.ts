import { NextResponse } from "next/server"

import { isLlmProvider, isValidKeyId, proxyLlmKeys } from "@/lib/api/llm-keys-proxy"

type Params = { params: Promise<{ provider: string; keyId: string }> }

/** PATCH /api/settings/llm-keys/{gemini|groq}/{keyId} */
export async function PATCH(req: Request, { params }: Params) {
  const { provider, keyId } = await params
  if (!isLlmProvider(provider)) {
    return NextResponse.json({ error: "Unknown provider." }, { status: 404 })
  }
  if (!isValidKeyId(keyId)) {
    return NextResponse.json({ error: "Invalid key identifier." }, { status: 400 })
  }

  let body: unknown
  try {
    body = await req.json()
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
  }

  const parsed = body as {
    label?: unknown
    isActive?: unknown
    isPrimary?: unknown
    dailyTokenLimit?: unknown
    clearDailyLimit?: unknown
  } | null

  const forward: Record<string, unknown> = {}
  if (typeof parsed?.label === "string") {
    forward.label = parsed.label.trim().slice(0, 48)
  }
  if (typeof parsed?.isActive === "boolean") {
    forward.isActive = parsed.isActive
  }
  if (typeof parsed?.isPrimary === "boolean") {
    forward.isPrimary = parsed.isPrimary
  }
  if (typeof parsed?.dailyTokenLimit === "number" && Number.isFinite(parsed.dailyTokenLimit) && parsed.dailyTokenLimit >= 0) {
    forward.dailyTokenLimit = Math.floor(parsed.dailyTokenLimit)
  }
  if (parsed?.clearDailyLimit === true) {
    forward.clearDailyLimit = true
  }

  return proxyLlmKeys("PATCH", `/user/llm-keys/${provider}/entries/${encodeURIComponent(keyId)}`, forward)
}

/** DELETE /api/settings/llm-keys/{gemini|groq}/{keyId} */
export async function DELETE(_req: Request, { params }: Params) {
  const { provider, keyId } = await params
  if (!isLlmProvider(provider)) {
    return NextResponse.json({ error: "Unknown provider." }, { status: 404 })
  }
  if (!isValidKeyId(keyId)) {
    return NextResponse.json({ error: "Invalid key identifier." }, { status: 400 })
  }
  return proxyLlmKeys("DELETE", `/user/llm-keys/${provider}/entries/${encodeURIComponent(keyId)}`)
}
