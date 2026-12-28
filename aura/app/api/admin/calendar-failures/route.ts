import { proxyAdmin } from "@/lib/api/admin-proxy"

export async function GET() {
  return proxyAdmin("GET", "/calendar-failures")
}
