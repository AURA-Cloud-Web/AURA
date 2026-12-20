import { saveLlmKey } from "@/lib/api/llm-keys-proxy"

type Params = { params: Promise<{ provider: string }> }

/** POST /api/admin/llm-keys/{gemini|groq}: add a shared key. */
export async function POST(req: Request, { params }: Params) {
  return saveLlmKey("platform", "POST", req, (await params).provider)
}
