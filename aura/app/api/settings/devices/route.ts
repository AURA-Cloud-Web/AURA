import type { NextRequest } from "next/server"

import { proxyDevices } from "@/lib/api/devices-proxy"

export async function GET(req: NextRequest) {
  return proxyDevices(req)
}
