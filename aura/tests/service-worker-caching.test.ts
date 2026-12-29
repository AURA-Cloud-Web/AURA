// @vitest-environment node
import { beforeAll, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  class NetworkOnly {}
  class NetworkFirst {
    constructor(readonly options: { plugins: { cacheKeyWillBeUsed: () => Promise<string> }[] }) {}
  }
  return { NetworkOnly, NetworkFirst, options: undefined as undefined | { runtimeCaching: Rule[] } }
})

type Rule = {
  matcher: (ctx: { url: URL; sameOrigin: boolean; request?: { mode: string } }) => boolean
  handler: unknown
}

vi.mock('serwist', () => ({
  NetworkOnly: h.NetworkOnly,
  NetworkFirst: h.NetworkFirst,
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

const firstRuleHandles = (path: string, sameOrigin = true) =>
  rules[0].matcher({ url: new URL(path, 'http://localhost:3000'), sameOrigin })

describe('every same-origin /api/ path is network-only', () => {
  it('uses NetworkOnly on the first rule', () => {
    expect(rules[0].handler).toBeInstanceOf(h.NetworkOnly)
  })

  it.each([
    '/api/admin/users', '/api/auth/session', '/api/calendar/status', '/api/chat',
    '/api/documents/x', '/api/ecampus/link', '/api/memory', '/api/profile/cohort',
    '/api/push/subscribe', '/api/speech', '/api/timetable/me',
    '/api/bug-report', '/api/some-future-route', '/api/new-feature/list?page=2', '/api',
  ])('matches %s as network-only', (path) => {
    expect(firstRuleHandles(path)).toBe(true)
  })
})

describe('non-API and cross-origin caching exclusions', () => {
  it('does not claim cross-origin requests', () => {
    expect(firstRuleHandles('/api/timetable/me', false)).toBe(false)
  })

  it.each(['/dashboard', '/_next/static/chunks/a.js', '/api-docs', '/apis', '/logo.svg'])(
    'leaves %s to the normal caching rules',
    (path) => {
      expect(firstRuleHandles(path)).toBe(false)
    },
  )

  it("keeps Serwist's default cache after the override", () => {
    expect(rules).toHaveLength(3)
    expect(rules[2].handler).toBe('DEFAULT_CACHE')
  })

  it('keeps one copy of the chat page, whatever its address asks for', async () => {
    const opens = (path: string, mode = 'navigate') =>
      rules[1].matcher({ url: new URL(path, 'http://localhost:3000'), sameOrigin: true, request: { mode } })
    expect([opens('/'), opens('/?chat=1'), opens('/?prompt=hi')]).toEqual([true, true, true])
    expect([opens('/dashboard'), opens('/?chat=1', 'cors')]).toEqual([false, false])
    const { options } = rules[1].handler as InstanceType<typeof h.NetworkFirst>
    expect(await options.plugins[0].cacheKeyWillBeUsed()).toBe('/')
  })
})

describe('notification URL sanitization', () => {
  it.each([
    [{ title: 'Booking', body: 'Updated', url: '/calendar', kind: 'booking_confirmed' }, 'Booking', '/dashboard?tab=appointments'],
    [{ title: 'Goal', body: 'Replan', url: '/calendar', kind: 'goal_replan' }, 'Goal', '/dashboard?tab=goals'],
    [{ title: 'Event', body: 'Invited', url: '/calendar', kind: 'shared_event_invited' }, 'Event', '/dashboard?tab=events'],
    [{ title: 'Bad', body: 'Blocked', url: '//evil.example/phish', kind: 'booking_proposed' }, 'Bad', '/dashboard?tab=appointments'],
  ])('sanitizes push payload %s -> %s', (payload, title, expectedUrl) => {
    showNotificationMock.mockClear()
    swListeners['push']({
      data: { json: () => payload },
      waitUntil: () => {},
    })
    expect(showNotificationMock).toHaveBeenCalledWith(
      title,
      expect.objectContaining({ data: { url: expectedUrl } }),
    )
  })

  it('sanitizes notificationclick URL before opening window', async () => {
    const openWindowMock = vi.fn(async () => undefined)
    ;(globalThis.self as unknown as { clients: unknown }).clients = {
      matchAll: vi.fn(async () => []),
      openWindow: openWindowMock,
    }
    let clickWait: Promise<unknown> | undefined
    swListeners['notificationclick']({
      notification: { close: vi.fn(), data: { url: '/calendar', kind: 'goal_replan' } },
      waitUntil: (p: Promise<unknown>) => { clickWait = p },
    })
    await clickWait
    expect(openWindowMock).toHaveBeenCalledWith('/dashboard?tab=goals')
  })
})
