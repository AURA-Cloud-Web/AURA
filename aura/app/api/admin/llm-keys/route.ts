import { proxyLlmKeys } from "@/lib/api/llm-keys-proxy"

/** GET /api/admin/llm-keys: the shared keys used for guests and users without their own key. */
export async function GET() {
  return proxyLlmKeys("platform", "GET", "")
}
