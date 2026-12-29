import { headers } from "next/headers"

// The first match wins: Edge and Samsung Internet also say "Chrome", and Chrome also says "Safari".
const BROWSERS: [RegExp, string][] = [
  [/Edg(A|iOS)?\//, "Edge"],
  [/OPR\/|Opera/, "Opera"],
  [/SamsungBrowser\//, "Samsung Internet"],
  [/Firefox\/|FxiOS\//, "Firefox"],
  [/Chrome\/|CriOS\//, "Chrome"],
  [/Safari\//, "Safari"],
]
const SYSTEMS: [RegExp, string][] = [
  [/iPhone/, "iPhone"],
  [/iPad/, "iPad"],
  [/Android/, "Android"],
  [/Windows/, "Windows"],
  [/CrOS/, "ChromeOS"],
  [/Mac OS X|Macintosh/, "Mac"],
  [/Linux/, "Linux"],
]

/** "Chrome on Windows". Enough to recognise a device, and all that is kept of it. */
export function describeDevice(userAgent: string | null | undefined): string {
  const match = (list: [RegExp, string][]) => list.find(([pattern]) => pattern.test(userAgent ?? ""))?.[1]
  return `${match(BROWSERS) ?? "Unknown browser"}${match(SYSTEMS) ? ` on ${match(SYSTEMS)}` : ""}`
}

/** The device behind the request being answered, or undefined outside of one. */
export async function currentDevice(): Promise<string | undefined> {
  try {
    return describeDevice((await headers()).get("user-agent"))
  } catch {
    return undefined
  }
}
