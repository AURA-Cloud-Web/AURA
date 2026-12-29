import { proxyAdmin } from "@/lib/api/admin-proxy"

export async function GET(req: Request) {
  const before = Number(new URL(req.url).searchParams.get("before"))
  return proxyAdmin("GET", `/changes${Number.isInteger(before) && before > 0 ? `?before=${before}` : ""}`)
}
