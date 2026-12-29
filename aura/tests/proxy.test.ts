// @vitest-environment node
//
// The auth gate in proxy.ts. Two ways a request used to skip it:
//   * PUBLIC_FILE is a suffix test on the whole path, so ANY url ending in
//     .json/.js/.txt/.map/... was waved through -- including /api/* routes
//     whose last segment is dynamic (e.g. /api/admin/bindings/5.json).
//   * ALWAYS_PUBLIC_PATHS used a bare startsWith, so "/api/auth" also exempted
//     /api/authors and "/offline" exempted /offline-anything, unlike the
//     segment-boundary check PUBLIC_API_PATHS already used.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { NextRequest } from 'next/server'

vi.mock('next-auth/jwt', () => ({ getToken: vi.fn() }))
import { getToken } from 'next-auth/jwt'
import { proxy } from '../proxy'

const mockToken = vi.mocked(getToken)

const req = (path: string) => new NextRequest(new URL(path, 'http://localhost:3000'))
const passedThrough = (res: Response) => res.headers.get('x-middleware-next') === '1'

beforeEach(() => {
  mockToken.mockReset()
  mockToken.mockResolvedValue(null) // signed out unless a test says otherwise
})

describe('API routes can no longer skip the gate with a file-looking suffix', () => {
  it.each([
    '/api/admin/bindings/5.json',
    '/api/admin/bug-reports/9.json',
    '/api/timetable/changes/1.json',
    '/api/anything.js',
    '/api/anything.txt',
    '/api/x/y.map',
    '/api/secret.svg',
  ])('401s %s when signed out', async (path) => {
    const res = await proxy(req(path))
    expect(passedThrough(res)).toBe(false)
    expect(res.status).toBe(401)
  })

  it('still lets a signed-in user through to the handler', async () => {
    mockToken.mockResolvedValue({ sub: 'u' } as never)
    expect(passedThrough(await proxy(req('/api/admin/bindings/5.json')))).toBe(true)
  })
})

describe('static assets are still public', () => {
  it.each([
    '/sw.js', '/manifest.webmanifest', '/logo.svg', '/icons/a.png',
    '/fonts/inter.woff2', '/robots.txt', '/some/chunk.js.map', '/data.json',
  ])('serves %s without a session', async (path) => {
    expect(passedThrough(await proxy(req(path)))).toBe(true)
    expect(mockToken).not.toHaveBeenCalled()
  })
})

describe('prefix exemptions stop at a path-segment boundary', () => {
  it.each([
    '/api/auth', '/api/auth/session', '/api/auth/callback/google',
    '/offline', '/offline/x', '/privacy', '/terms', '/favicon.ico', '/_next/data/x',
  ])('%s is public', async (path) => {
    expect(passedThrough(await proxy(req(path)))).toBe(true)
  })

  it.each([
    '/api/authors', '/api/authentication/x', '/api/authx',
  ])('%s is NOT swallowed by the /api/auth exemption', async (path) => {
    const res = await proxy(req(path))
    expect(res.status).toBe(401)
  })

  it.each(['/offline-anything', '/privacy-anything', '/terms-anything'])(
    '%s is a normal gated page, not a public page',
    async (path) => {
      const res = await proxy(req(path))
      expect(passedThrough(res)).toBe(false)
      expect(res.status).toBe(307)
      expect(res.headers.get('location')).toContain('/login')
    },
  )
})

describe('guest-chat API paths stay reachable without a session', () => {
  it.each(['/api/chat', '/api/chat/stream', '/api/documents/abc', '/api/memory'])(
    '%s is public', async (path) => {
      expect(passedThrough(await proxy(req(path)))).toBe(true)
    })

  it.each(['/api/chatter', '/api/memoryx'])('%s is not', async (path) => {
    expect((await proxy(req(path))).status).toBe(401)
  })
})

describe('the rest of the gate is unchanged', () => {
  it('redirects a signed-out page request to /login', async () => {
    const res = await proxy(req('/dashboard'))
    expect(res.status).toBe(307)
    expect(res.headers.get('location')).toContain('/login')
  })

  it('lets a signed-out visitor see /login', async () => {
    expect(passedThrough(await proxy(req('/login')))).toBe(true)
  })

  it('sends a signed-in user away from /login', async () => {
    mockToken.mockResolvedValue({ sub: 'u' } as never)
    const res = await proxy(req('/login'))
    expect(res.status).toBe(307)
    expect(new URL(res.headers.get('location')!).pathname).toBe('/')
  })

  it('lets a signed-in user reach a page', async () => {
    mockToken.mockResolvedValue({ sub: 'u' } as never)
    expect(passedThrough(await proxy(req('/dashboard')))).toBe(true)
  })

  it('answers 401 JSON (not a redirect) for a signed-out API call', async () => {
    const res = await proxy(req('/api/timetable/me'))
    expect(res.status).toBe(401)
    expect(await res.json()).toEqual({ error: 'Unauthorized' })
  })
})

describe('someone who still owes their authenticator code', () => {
  beforeEach(() => mockToken.mockResolvedValue({ role: 'student', erpId: 'S1', twoFactor: 'e1' } as never))

  it('is led to the page that asks for it, from anywhere', async () => {
    for (const path of ['/', '/dashboard', '/login']) {
      expect((await proxy(req(path))).headers.get('location')).toBe('http://localhost:3000/two-factor')
    }
    expect(passedThrough(await proxy(req('/two-factor')))).toBe(true)
    expect(passedThrough(await proxy(req('/api/auth/two-factor')))).toBe(true)
  })

  it('gets nothing from the API', async () => {
    expect((await proxy(req('/api/timetable/me'))).status).toBe(401)
  })
})

describe('changes sent by a page of another site are refused', () => {
  const send = (headers: Record<string, string>, path = '/api/chat', method = 'POST') =>
    proxy(new NextRequest(new URL(path, 'http://localhost:3000'), {
      method, headers: { host: 'localhost:3000', ...headers },
    }))

  it.each([
    ['a modern browser', { 'sec-fetch-site': 'cross-site', origin: 'https://evil.example' }],
    ['a neighbouring subdomain', { 'sec-fetch-site': 'same-site' }],
    ['an older browser', { origin: 'https://evil.example' }],
    ['a page that hides its origin', { origin: 'null' }],
  ])('refuses %s', async (_, headers) => {
    expect((await send(headers as Record<string, string>)).status).toBe(403)
  })

  it('covers the sign-in routes too', async () => {
    expect((await send({ 'sec-fetch-site': 'cross-site' }, '/api/auth/signout')).status).toBe(403)
  })

  it.each([
    ['its own pages', { 'sec-fetch-site': 'same-origin', origin: 'http://localhost:3000' }],
    ['its own pages in an older browser', { origin: 'http://localhost:3000' }],
    ['its own pages behind a proxy', { origin: 'https://aura.example', 'x-forwarded-host': 'aura.example' }],
    ['a script', {}],
  ])('accepts %s', async (_, headers) => {
    expect(passedThrough(await send(headers as Record<string, string>))).toBe(true)
  })

  it('leaves links from other sites alone', async () => {
    expect((await send({ 'sec-fetch-site': 'cross-site' }, '/api/auth/callback/google', 'GET')).status).not.toBe(403)
  })
})
