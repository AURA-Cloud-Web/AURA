import { NextResponse } from "next/server"

import { isLlmProvider, proxyLlmKeys, saveLlmKey } from "@/lib/api/llm-keys-proxy"

type Params = { params: Promise<{ provider: string }> }

/** PUT /api/settings/llm-keys/{gemini|groq}: replace the primary key. */
export async function PUT(req: Request, { params }: Params) {
  return saveLlmKey("user", "PUT", req, (await params).provider)
}

/** POST /api/settings/llm-keys/{gemini|groq}: add another key. */
export async function POST(req: Request, { params }: Params) {
  return saveLlmKey("user", "POST", req, (await params).provider)
}

/** DELETE /api/settings/llm-keys/{gemini|groq}: remove every key for the provider. */
export async function DELETE(_req: Request, { params }: Params) {
  const { provider } = await params
  if (!isLlmProvider(provider)) {
    return NextResponse.json({ error: "Unknown provider." }, { status: 404 })
  }
  return proxyLlmKeys("user", "DELETE", `/${provider}`)
}
