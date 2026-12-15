// @vitest-environment node
//
// app/sw.ts is the PWA service worker. Serwist's default cache NetworkFirst-
// caches every same-origin GET to /api/* for 24h, and the app's override used
// to be an allowlist of prefixes. That fails open: any API route not on the
// list (new routes, or /api/bug-report, which had no entry) fell through to
// the default and its authenticated response was stored in CacheStorage --
// where it outlives logout, possibly on a shared lab computer.
//
// The worker can't run here, so this loads the module with serwist mocked and
// inspects the runtimeCaching table it hands to `new Serwist(...)`.
import { beforeAll, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  class NetworkOnly {}
  return { NetworkOnly, options: undefined as undefined | { runtimeCaching: Rule[] } }
})

type Rule = {
  matcher: (ctx: { url: URL; sameOrigin: boolean }) => boolean
  handler: unknown
}

vi.mock('serwist', () => ({
  NetworkOnly: h.NetworkOnly,
  Serwist: class {
    constructor(options: { runtimeCaching: Rule[] }) {
      h.options = options
    }
    addEventListeners() {}
  },
}))
vi.mock('@serwist/next/worker', () => ({
  defaultCache: [{ matcher: () => true, handler: 'DEFAULT_CACHE' }],
}))

let rules: Rule[]

const swListeners: Record<string, (ev: unknown) => void> = {}
const showNotificationMock = vi.fn(async () => {})

beforeAll(async () => {
  vi.stubGlobal('self', {
    __SW_MANIFEST: [],
    addEventListener: vi.fn((event: string, cb: (ev: unknown) => void) => {
      swListeners[event] = cb
    }),
    registration: { showNotification: showNotificationMock },
  })
  await import('../app/sw')
  rules = h.options!.runtimeCaching
})

const url = (path: string, origin = 'http://localhost:3000') => new URL(path, origin)
const firstRuleHandles = (path: string, sameOrigin = true) =>
  rules[0].matcher({ url: url(path), sameOrigin })

describe('every same-origin /api/ path is network-only', () => {
  it('the first rule uses NetworkOnly', () => {
    expect(rules[0].handler).toBeInstanceOf(h.NetworkOnly)
  })

  it.each([
    '/api/admin/users', '/api/auth/session', '/api/calendar/status', '/api/chat',
    '/api/documents/x', '/api/ecampus/link', '/api/memory', '/api/profile/cohort',
    '/api/push/subscribe', '/api/speech', '/api/timetable/me',
  ])('%s (already protected before)', (path) => {
    expect(firstRuleHandles(path)).toBe(true)
  })

  it.each([
    '/api/bug-report',                  // had no entry on the old list
    '/api/some-future-route',           // a route nobody has added yet
    '/api/new-feature/list?page=2',
    '/api',
  ])('%s is no longer left to the cache-everything default', (path) => {
    expect(firstRuleHandles(path)).toBe(true)
  })
})

describe('what is deliberately not affected', () => {
  it('does not claim cross-origin requests', () => {
    expect(firstRuleHandles('/api/timetable/me', false)).toBe(false)
  })

  it.each(['/dashboard', '/_next/static/chunks/a.js', '/api-docs', '/apis', '/logo.svg'])(
    'leaves %s to the normal caching rules', (path) => {
      expect(firstRuleHandles(path)).toBe(false)
    })

  it('keeps Serwist\'s default cache for everything else, after the override', () => {
    expect(rules).toHaveLength(2)
    expect(rules[1].handler).toBe('DEFAULT_CACHE')
  })
})

describe('notification URL sanitization', () => {
  it('rewrites legacy /calendar notification URLs to active /dashboard tabs and blocks open redirects', () => {
    const pushCb = swListeners['push']
    expect(pushCb).toBeTypeOf('function')

    const fire = (payload: Record<string, unknown>) => {
      let waitPromise: Promise<unknown> | undefined
      showNotificationMock.mockClear()
      pushCb({
        data: { json: () => payload },
        waitUntil: (p: Promise<unknown>) => { waitPromise = p },
      })
      return waitPromise
    }

    fire({ title: 'Booking', body: 'Updated', url: '/calendar', kind: 'booking_confirmed' })
    expect(showNotificationMock).toHaveBeenCalledWith(
      'Booking',
      expect.objectContaining({ data: { url: '/dashboard?tab=appointments' } }),
    )

    fire({ title: 'Goal', body: 'Replan', url: '/calendar', kind: 'goal_replan' })
    expect(showNotificationMock).toHaveBeenCalledWith(
      'Goal',
      expect.objectContaining({ data: { url: '/dashboard?tab=goals' } }),
    )

    fire({ title: 'Event', body: 'Invited', url: '/calendar', kind: 'shared_event_invited' })
    expect(showNotificationMock).toHaveBeenCalledWith(
      'Event',
      expect.objectContaining({ data: { url: '/dashboard?tab=events' } }),
    )

    fire({ title: 'Bad', body: 'Blocked', url: '//evil.example/phish', kind: 'booking_proposed' })
    expect(showNotificationMock).toHaveBeenCalledWith(
      'Bad',
      expect.objectContaining({ data: { url: '/dashboard?tab=appointments' } }),
    )

    const clickCb = swListeners['notificationclick']
    expect(clickCb).toBeTypeOf('function')
    const openWindowMock = vi.fn(async () => undefined)
    ;(globalThis.self as unknown as { clients: unknown }).clients = {
      matchAll: vi.fn(async () => []),
      openWindow: openWindowMock,
    }
    let clickWait: Promise<unknown> | undefined
    clickCb({
      notification: { close: vi.fn(), data: { url: '/calendar', kind: 'goal_replan' } },
      waitUntil: (p: Promise<unknown>) => { clickWait = p },
    })
    return clickWait?.then(() => {
      expect(openWindowMock).toHaveBeenCalledWith('/dashboard?tab=goals')
    })
  })
})
