import { defaultCache } from "@serwist/next/worker"
import type { PrecacheEntry, RuntimeCaching, SerwistGlobalConfig } from "serwist"
import { NetworkFirst, NetworkOnly, Serwist } from "serwist"

declare global {
  interface WorkerGlobalScope extends SerwistGlobalConfig {
    __SW_MANIFEST: (PrecacheEntry | string)[] | undefined
  }
}

declare const self: WorkerGlobalScope

// Serwist's defaultCache NetworkFirst-caches every same-origin GET to /api/*
// (the "apis" rule) for 24h. Everything under /api/ here is authenticated or
// per-identity -- timetable, profile, memory, admin, chat -- so none of it may
// be cached: always hit the network and never serve a stale copy. (A stored
// copy would also outlive logout in CacheStorage, on a possibly shared lab
// machine.) Memory/profile/calendar writes are the same story in a different
// shape: a cached response can make a successful delete look like it failed.
//
// This used to be an allowlist of prefixes, which fails open: any new /api/*
// route added later (e.g. /api/bug-report had no entry) was silently cached
// until someone remembered to extend the list. Matching ALL of /api/ makes the
// safe behaviour the default. Matched before defaultCache so this rule wins.
const isApiPath = (pathname: string) => pathname === "/api" || pathname.startsWith("/api/")

const runtimeCaching: RuntimeCaching[] = [
  {
    matcher: ({ url, sameOrigin }) => sameOrigin && isApiPath(url.pathname),
    handler: new NetworkOnly(),
  },
  {
    // The chat page is the same whatever its address asks for (/?chat=…), so one copy
    // serves every chat offline, and no question from /?prompt=… is kept in a cache key.
    matcher: ({ request, url, sameOrigin }) => sameOrigin && request.mode === "navigate" && url.pathname === "/",
    handler: new NetworkFirst({
      cacheName: "chat-page",
      plugins: [{ cacheKeyWillBeUsed: async () => "/" }],
    }),
  },
  ...defaultCache,
]

const serwist = new Serwist({
  precacheEntries: self.__SW_MANIFEST,
  skipWaiting: true,
  clientsClaim: true,
  navigationPreload: true,
  runtimeCaching,
  fallbacks: {
    entries: [
      {
        url: "/offline",
        matcher({ request }: { request: Request }) {
          return request.destination === "document"
        },
      },
    ],
  },
})

function defaultTabForKind(kind?: string): string {
  const normalized = typeof kind === "string" ? kind.toLowerCase() : ""
  if (normalized.includes("booking") || normalized.includes("appointment")) {
    return "/dashboard?tab=appointments"
  }
  if (normalized.includes("goal") || normalized.includes("replan")) {
    return "/dashboard?tab=goals"
  }
  if (normalized.includes("event") || normalized.includes("rsvp")) {
    return "/dashboard?tab=events"
  }
  return "/dashboard"
}

function sanitizeNotificationUrl(rawUrl: unknown, kind?: string): string {
  if (typeof rawUrl === "string" && rawUrl.startsWith("/") && !rawUrl.startsWith("//")) {
    if (rawUrl === "/calendar" || rawUrl.startsWith("/calendar?") || rawUrl.startsWith("/calendar/")) {
      return defaultTabForKind(kind)
    }
    return rawUrl
  }
  return defaultTabForKind(kind)
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
self.addEventListener("push", (event: any) => {
  let data: { title: string; body: string; url: string; tag?: string; kind?: string } = {
    title: "AURA",
    body: "You have a calendar update.",
    url: "/dashboard",
  }
  try {
    if (event.data) {
      data = { ...data, ...event.data.json() }
    }
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  } catch (err) {
    // Non-JSON push payload — fall back to defaults above.
  }

  const targetUrl = sanitizeNotificationUrl(data.url, data.kind)

  event.waitUntil(
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (self as any).registration.showNotification(data.title, {
      body: data.body,
      icon: "/icon-192.png",
      badge: "/icon-32.png",
      data: { url: targetUrl },
      // No shared default: a repeated tag silently replaces the notification on
      // screen, so the next class reminder would arrive without an alert.
      tag: data.tag,
    })
  )
})

// eslint-disable-next-line @typescript-eslint/no-explicit-any
self.addEventListener("notificationclick", (event: any) => {
  event.notification.close()
  const url = sanitizeNotificationUrl(
    event.notification.data?.url,
    event.notification.data?.kind,
  )

  event.waitUntil(
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (self as any).clients.matchAll({ type: "window", includeUncontrolled: true }).then((clientList: any[]) => {
      for (const client of clientList) {
        if (client.url.includes(url) && "focus" in client) {
          return client.focus()
        }
      }
      if (clientList.length > 0 && "navigate" in clientList[0] && "focus" in clientList[0]) {
        return clientList[0].navigate(url).then(() => clientList[0].focus())
      }
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      if ((self as any).clients.openWindow) {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        return (self as any).clients.openWindow(url)
      }
    })
  )
})

serwist.addEventListeners()
