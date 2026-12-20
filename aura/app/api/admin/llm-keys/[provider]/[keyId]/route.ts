import { removeLlmKey, updateLlmKey } from "@/lib/api/llm-keys-proxy"

type Params = { params: Promise<{ provider: string; keyId: string }> }

/** PATCH /api/admin/llm-keys/{gemini|groq}/{keyId} */
export async function PATCH(req: Request, { params }: Params) {
  const { provider, keyId } = await params
  return updateLlmKey("platform", req, provider, keyId)
}

/** DELETE /api/admin/llm-keys/{gemini|groq}/{keyId} */
export async function DELETE(_req: Request, { params }: Params) {
  const { provider, keyId } = await params
  return removeLlmKey("platform", provider, keyId)
}
