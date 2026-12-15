import { NextResponse } from "next/server"

import { isLlmProvider, proxyLlmKeys } from "@/lib/api/llm-keys-proxy"

type Params = { params: Promise<{ provider: string }> }

async function handleKeyMutation(
  req: Request,
  provider: string,
  method: "PUT" | "POST",
  backendPath: string,
) {
  if (!isLlmProvider(provider)) {
    return NextResponse.json({ error: "Unknown provider." }, { status: 404 })
  }

  let body: unknown
  try {
    body = await req.json()
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
  }
  const parsed = body as { apiKey?: unknown; label?: unknown; dailyTokenLimit?: unknown } | null
  const apiKey = parsed?.apiKey
  if (typeof apiKey !== "string" || apiKey.length > 512) {
    return NextResponse.json({ error: "Enter a valid API key." }, { status: 400 })
  }

  const forward: Record<string, unknown> = { apiKey }
  if (typeof parsed?.label === "string" && parsed.label.trim().length > 0) {
    forward.label = parsed.label.trim().slice(0, 48)
  }
  if (typeof parsed?.dailyTokenLimit === "number" && Number.isFinite(parsed.dailyTokenLimit) && parsed.dailyTokenLimit >= 0) {
    forward.dailyTokenLimit = Math.floor(parsed.dailyTokenLimit)
  }

  return proxyLlmKeys(method, backendPath, forward)
}

/** PUT /api/settings/llm-keys/{gemini|groq}  body: { apiKey, label?, dailyTokenLimit? } */
export async function PUT(req: Request, { params }: Params) {
  const { provider } = await params
  return handleKeyMutation(req, provider, "PUT", `/user/llm-keys/${provider}`)
}

/** POST /api/settings/llm-keys/{gemini|groq}  body: { apiKey, label?, dailyTokenLimit? } */
export async function POST(req: Request, { params }: Params) {
  const { provider } = await params
  return handleKeyMutation(req, provider, "POST", `/user/llm-keys/${provider}/entries`)
}

/** DELETE /api/settings/llm-keys/{gemini|groq} */
export async function DELETE(_req: Request, { params }: Params) {
  const { provider } = await params
  if (!isLlmProvider(provider)) {
    return NextResponse.json({ error: "Unknown provider." }, { status: 404 })
  }
  return proxyLlmKeys("DELETE", `/user/llm-keys/${provider}`)
}
