import { proxyLlmKeys } from "@/lib/api/llm-keys-proxy"

/** GET /api/settings/llm-keys: which providers the user has a key for + today's quota. */
export async function GET() {
  return proxyLlmKeys("GET", "/user/llm-keys")
}
