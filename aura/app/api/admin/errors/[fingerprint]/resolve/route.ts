import { proxyAdmin } from "@/lib/api/admin-proxy"

export async function POST(_req: Request, { params }: { params: Promise<{ fingerprint: string }> }) {
  return proxyAdmin("POST", `/errors/${encodeURIComponent((await params).fingerprint)}/resolve`)
}
