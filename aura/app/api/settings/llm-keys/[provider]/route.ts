import { NextResponse } from "next/server"

import { isLlmProvider, proxyLlmKeys } from "@/lib/api/llm-keys-proxy"

type Params = { params: Promise<{ provider: string }> }

/** PUT /api/settings/llm-keys/{gemini|groq}  body: { apiKey } */
export async function PUT(req: Request, { params }: Params) {
  const { provider } = await params
  if (!isLlmProvider(provider)) {
    return NextResponse.json({ error: "Unknown provider." }, { status: 404 })
  }

  let body: unknown
  try {
    body = await req.json()
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
  }
  const apiKey = (body as { apiKey?: unknown } | null)?.apiKey
  if (typeof apiKey !== "string" || apiKey.length > 512) {
    return NextResponse.json({ error: "Enter a valid API key." }, { status: 400 })
  }

  return proxyLlmKeys("PUT", `/user/llm-keys/${provider}`, { apiKey })
}

/** DELETE /api/settings/llm-keys/{gemini|groq} */
export async function DELETE(_req: Request, { params }: Params) {
  const { provider } = await params
  if (!isLlmProvider(provider)) {
    return NextResponse.json({ error: "Unknown provider." }, { status: 404 })
  }
  return proxyLlmKeys("DELETE", `/user/llm-keys/${provider}`)
}
