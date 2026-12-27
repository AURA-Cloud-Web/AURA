import { proxyAdmin } from "@/lib/api/admin-proxy"

export async function GET(req: Request) {
  const all = new URL(req.url).searchParams.get("include_resolved") === "true"
  return proxyAdmin("GET", `/errors?include_resolved=${all}`)
}
