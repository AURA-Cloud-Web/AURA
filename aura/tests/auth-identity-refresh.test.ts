// @vitest-environment node
//
// Server-side NextAuth behaviour, so it runs in Node rather than jsdom (jsdom
// replaces AbortSignal, which would misrepresent the timeout path).
//
// The bug: role / erpId / cohort were copied into the NextAuth token once, at
// sign-in, and trusted for the whole 30-day session. Both the Next.js admin
// routes (session.user.role) and the internal JWT minted for the backend carry
// that frozen claim, so "revoke dashboard access" did not reach a signed-in
// admin until their cookie expired. The jwt() callback now re-validates the
// identity (read-only) on a short interval.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { JWT } from 'next-auth/jwt'
import { jsonResponse } from './helpers/test-utils'

const signOutMock = vi.hoisted(() => vi.fn(async () => {}))
vi.mock('next-auth/react', () => ({ signOut: signOutMock }))
vi.mock('@/lib/toast', () => ({ toastError: vi.fn() }))

import { authOptions } from '../lib/auth/options'
import { apiFetch } from '../lib/auth-client'
import { shouldUseSecureAuthCookies } from '../lib/auth/guest-identity'
import { signInternalJwt, signSessionInternalJwt, signTwoFactorTicket, verifyInternalJwt } from '../lib/auth/internal-jwt'
import { isTwoFactorPending } from '../lib/auth/two-factor'

type JwtCb = NonNullable<NonNullable<typeof authOptions.callbacks>['jwt']>
const jwt = authOptions.callbacks!.jwt as JwtCb

let seq = 0
const freshEmail = () => `student${++seq}@dau.ac.in` // the cache is module-level: never reuse an email

function signedInToken(email: string, over: Partial<JWT> = {}): JWT {
  return {
    email,
    role: 'admin',
    erpId: 'ADM9',
    department: 'IT',
    fullName: 'Old Name',
    currentYear: 2,
    currentSem: 3,
    currentSec: 'A',
    ...over,
  } as JWT
}

const callJwt = (token: JWT, user?: unknown) =>
  jwt({ token, user: user as never, account: null, trigger: undefined } as never)

function body(over: Record<string, unknown> = {}) {
  return {
    role: 'admin',
    erp_id: 'ADM9',
    department: 'IT',
    full_name: 'Old Name',
    current_year: 2,
    current_sem: 3,
    current_sec: 'A',
    current_lab_group: null,
    ...over,
  }
}

const json = (data: unknown, status = 200) => Promise.resolve(jsonResponse(data, status))

let fetchMock: ReturnType<typeof vi.fn>

beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  vi.spyOn(console, 'error').mockImplementation(() => {})
  delete process.env.IDENTITY_REFRESH_SECONDS
  delete process.env.ENABLE_DEMO_ACCOUNTS
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('revocation reaches an already-signed-in user', () => {
  it('ends the session when the backend says the account is gone (404)', async () => {
    const email = freshEmail()
    fetchMock.mockImplementation(() => json({ detail: 'No active account' }, 404))
    await expect(callJwt(signedInToken(email))).rejects.toThrow(/no longer active/i)
  })

  it('asks the backend for a READ-ONLY lookup, with a timeout', async () => {
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body()))
    await callJwt(signedInToken(email))
    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toContain('/internal/resolve-identity?')
    expect(String(url)).toContain(`email=${encodeURIComponent(email)}`)
    expect(String(url)).toContain('refresh=true')
    expect(init.signal).toBeDefined()
    expect(init.headers['X-Internal-Secret']).toBe('mock-secret')
  })

  it('applies a demotion: a revoked admin comes back as faculty', async () => {
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body({ role: 'faculty', erp_id: 'FAC9', department: 'ICT', faculty_initials: 'PA' })))
    const out = await callJwt(signedInToken(email))
    expect(out.role).toBe('faculty')
    expect(out.erpId).toBe('FAC9')
    expect(out.department).toBe('ICT')
    expect(out.facultyInitials).toBe('PA')
  })

  it('applies a cohort change (e.g. a new semester) instead of freezing it for 30 days', async () => {
    const email = freshEmail()
    fetchMock.mockImplementation(() =>
      json(body({ role: 'student', erp_id: 'S1', current_year: 3, current_sem: 5, current_sec: 'B' })))
    const out = await callJwt(signedInToken(email, { role: 'student', erpId: 'S1' }))
    expect([out.currentYear, out.currentSem, out.currentSec]).toEqual([3, 5, 'B'])
  })

  it('carries "student and admin" and drops only the admin half on revoke', async () => {
    vi.useFakeTimers()
    const sessionCb = authOptions.callbacks!.session!
    const read = async (token: JWT) =>
      ((await sessionCb({ session: { user: {}, expires: '' }, token } as never)) as { user: { role: string; isAdmin: boolean } }).user
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body({ role: 'student', erp_id: 'S1', is_admin: true })))
    expect(await read(await callJwt(signedInToken(email, { role: 'student' })))).toMatchObject({ role: 'student', isAdmin: true })

    const revoked = freshEmail()
    fetchMock.mockImplementation(() => json(body({ role: 'student', erp_id: 'S1', is_admin: false })))
    const token = await callJwt(signedInToken(revoked, { role: 'student', isAdmin: true }))
    expect(await read(token)).toMatchObject({ role: 'student', isAdmin: false })
  })

  it('leaves an unchanged identity as it was', async () => {
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body()))
    const out = await callJwt(signedInToken(email))
    expect(out.role).toBe('admin')
    expect(out.erpId).toBe('ADM9')
  })
})

describe('an outage must never log people out', () => {
  it.each([
    ['500', () => json({ detail: 'boom' }, 500)],
    ['502', () => json({ detail: 'bad gateway' }, 502)],
    ['401 (secret misconfigured)', () => json({ detail: 'nope' }, 401)],
    ['403 (IP allowlist)', () => json({ detail: 'nope' }, 403)],
    ['network failure', () => Promise.reject(new TypeError('fetch failed'))],
    ['timeout', () => Promise.reject(new DOMException('timed out', 'TimeoutError'))],
    ['200 with invalid JSON', () => Promise.resolve(new Response('not json', { status: 200 }))],
    ['200 with missing identity', () => json({})],
    ['200 with invalid role', () => json(body({ role: 'superadmin' }))],
    ['200 with invalid ERP ID', () => json(body({ erp_id: 42 }))],
  ])('keeps the existing claims on %s', async (_label, impl) => {
    const email = freshEmail()
    fetchMock.mockImplementation(impl)
    const out = await callJwt(signedInToken(email))
    expect(out.role).toBe('admin')
    expect(out.erpId).toBe('ADM9')
  })
})

describe('it is not a backend call per request', () => {
  it('caches a good answer for the interval, then asks again', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-09-28T10:00:00Z'))
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body()))
    await callJwt(signedInToken(email))
    await callJwt(signedInToken(email))
    vi.setSystemTime(new Date('2026-09-28T10:00:59Z'))
    await callJwt(signedInToken(email))
    expect(fetchMock).toHaveBeenCalledTimes(1)
    vi.setSystemTime(new Date('2026-09-28T10:01:01Z'))
    await callJwt(signedInToken(email))
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('retries a failed lookup soon, but not on every request', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-09-28T10:00:00Z'))
    const email = freshEmail()
    fetchMock.mockImplementation(() => json({ detail: 'down' }, 503))
    await callJwt(signedInToken(email))
    await callJwt(signedInToken(email))
    expect(fetchMock).toHaveBeenCalledTimes(1)          // a down backend is not hammered
    vi.setSystemTime(new Date('2026-09-28T10:00:16Z'))
    await callJwt(signedInToken(email))
    expect(fetchMock).toHaveBeenCalledTimes(2)          // ...but is retried well before a full interval
  })

  it('shares one in-flight lookup between concurrent requests for the same user', async () => {
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body()))
    await Promise.all([
      callJwt(signedInToken(email)),
      callJwt(signedInToken(email)),
      callJwt(signedInToken(email)),
    ])
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('does not share results between different users', async () => {
    fetchMock.mockImplementation(() => json(body()))
    await callJwt(signedInToken(freshEmail()))
    await callJwt(signedInToken(freshEmail()))
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('never caches "gone", so a reactivated user is not bounced by a stale answer', async () => {
    const email = freshEmail()
    fetchMock.mockImplementationOnce(() => json({ detail: 'gone' }, 404))
    await expect(callJwt(signedInToken(email))).rejects.toThrow()
    // An admin reactivates the account; the user signs back in and reads the session.
    fetchMock.mockImplementationOnce(() => json(body()))
    await expect(callJwt(signedInToken(email))).resolves.toBeTruthy()
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})

describe('who is (not) re-validated', () => {
  it('skips anonymous guests (role "guest", no email)', async () => {
    const out = await callJwt({ role: 'guest', erpId: 'guest-abc' } as JWT)
    expect(fetchMock).not.toHaveBeenCalled()
    expect(out.role).toBe('guest')
  })

  it('skips a DAU user who resolved to guest (no account row to re-validate)', async () => {
    await callJwt(signedInToken(freshEmail(), { role: 'guest', erpId: 'GUEST_X' }))
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('skips a token with no erpId', async () => {
    await callJwt(signedInToken(freshEmail(), { erpId: undefined }))
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('skips demo accounts when demo mode is on (they have no database row)', async () => {
    process.env.ENABLE_DEMO_ACCOUNTS = 'true'
    await callJwt(signedInToken('demo.admin@dau.ac.in', { erpId: 'ADM123' }))
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('does NOT exempt a demo token once demo mode is off: a stale demo session ends', async () => {
    delete process.env.ENABLE_DEMO_ACCOUNTS
    fetchMock.mockImplementation(() => json({ detail: 'gone' }, 404))
    await expect(
      callJwt(signedInToken('demo.admin@dau.ac.in', { erpId: 'ADM123' })),
    ).rejects.toThrow()
  })

  it('does not refresh at sign-in (user present): the login path is unchanged', async () => {
    const user = {
      email: freshEmail(), role: 'student', erpId: 'S7', department: 'ICT',
      fullName: 'New Student', currentYear: 1, currentSem: 1, currentSec: 'A',
    }
    const out = await callJwt({} as JWT, user)
    expect(fetchMock).not.toHaveBeenCalled()
    expect(out.role).toBe('student')
    expect(out.erpId).toBe('S7')
  })
})

describe('operator controls', () => {
  it('IDENTITY_REFRESH_SECONDS=0 disables the refresh entirely (the previous behaviour)', async () => {
    process.env.IDENTITY_REFRESH_SECONDS = '0'
    const out = await callJwt(signedInToken(freshEmail()))
    expect(fetchMock).not.toHaveBeenCalled()
    expect(out.role).toBe('admin')
  })

  it('a custom interval is honoured', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-09-28T10:00:00Z'))
    process.env.IDENTITY_REFRESH_SECONDS = '300'
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body()))
    await callJwt(signedInToken(email))
    vi.setSystemTime(new Date('2026-09-28T10:04:00Z'))
    await callJwt(signedInToken(email))
    expect(fetchMock).toHaveBeenCalledTimes(1)
    vi.setSystemTime(new Date('2026-09-28T10:05:01Z'))
    await callJwt(signedInToken(email))
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it.each(['abc', '-5', 'NaN'])('an invalid value (%s) falls back to the 60s default, not "never" or "always"', async (bad) => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-09-28T10:00:00Z'))
    process.env.IDENTITY_REFRESH_SECONDS = bad
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body()))
    await callJwt(signedInToken(email))
    await callJwt(signedInToken(email))
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

describe('the login-time lookup is unchanged', () => {
  it.each([true, false])('offers key setup only for a new registration (%s)', async (first) => {
    const email = freshEmail()
    const user = { email }
    fetchMock.mockImplementation(() => json(body({ role: 'student', erp_id: 'S1', new_registration: first || undefined })))
    await authOptions.callbacks!.signIn!({
      user: user as never, account: { provider: 'google' } as never,
      profile: { hd: 'dau.ac.in', email_verified: true } as never, email: undefined, credentials: undefined,
    })
    const token = await callJwt({ email }, user)
    const session = await authOptions.callbacks!.session!({ session: { user: {}, expires: '' }, token } as never)
    expect(session.user).toMatchObject({ newRegistration: first, erpId: 'S1' })
  })

  it('signIn resolves WITHOUT refresh=true (so it still performs the login write-through)', async () => {
    const email = `login${++seq}@dau.ac.in`
    fetchMock.mockImplementation(() => json(body({ role: 'student', erp_id: 'S1' })))
    const user = { email } as { email: string; role?: string }
    const ok = await authOptions.callbacks!.signIn!({
      user: user as never, account: { provider: 'google' } as never,
      profile: { hd: 'dau.ac.in', email_verified: true } as never, email: undefined, credentials: undefined,
    })
    expect(ok).toBe(true)
    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toContain(`email=${encodeURIComponent(email)}`)
    expect(String(url)).not.toContain('refresh')
    expect(init.signal).toBeDefined()
  })

  it('logs a warning (not console.error) on refresh TimeoutError and preserves existing claims', async () => {
    const email = freshEmail()
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const errSpy = vi.mocked(console.error)
    errSpy.mockClear()
    fetchMock.mockImplementation(() => Promise.reject(new DOMException('The operation was aborted due to timeout', 'TimeoutError')))
    const out = await callJwt(signedInToken(email))
    expect(out.role).toBe('admin')
    expect(out.erpId).toBe('ADM9')
    expect(warnSpy).toHaveBeenCalledTimes(1)
    expect(errSpy).not.toHaveBeenCalled()
  })

  it('waits for fresh identity after the cache expires', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-09-28T10:00:00Z'))
    const email = freshEmail()
    fetchMock.mockImplementationOnce(() => json(body({ role: 'student', erp_id: 'S_SWR', current_sem: 4 })))
    const first = await callJwt(signedInToken(email, { role: 'student', erpId: 'S_SWR' }))
    expect(first.currentSem).toBe(4)

    vi.setSystemTime(new Date('2026-09-28T10:01:05Z'))
    let resolvePending: ((r: Response) => void) | undefined
    fetchMock.mockImplementationOnce(
      () => new Promise<Response>((resolve) => { resolvePending = resolve }),
    )
    const second = callJwt(signedInToken(email, { role: 'student', erpId: 'S_SWR' }))
    await vi.waitFor(() => expect(resolvePending).toBeDefined())
    expect(fetchMock).toHaveBeenCalledTimes(2)
    resolvePending?.(new Response(JSON.stringify(body({ role: 'student', erp_id: 'S_SWR', current_sem: 5 })), { status: 200 }))
    expect((await second).currentSem).toBe(5)
  })

  it('rejects a deactivated session on the first expired read', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-09-28T10:00:00Z'))
    const email = freshEmail()
    fetchMock.mockImplementationOnce(() => json(body({ role: 'student', erp_id: 'S_REV', current_sem: 4 })))
    const first = await callJwt(signedInToken(email, { role: 'student', erpId: 'S_REV' }))
    expect(first.currentSem).toBe(4)

    vi.setSystemTime(new Date('2026-09-28T10:01:05Z'))
    fetchMock.mockImplementationOnce(() => json({ detail: 'No active account' }, 404))
    await expect(callJwt(signedInToken(email, { role: 'student', erpId: 'S_REV' }))).rejects.toThrow(/no longer active/i)
  })

  it('signIn turns a lookup timeout into ServerError without throwing', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    fetchMock.mockImplementation(() => Promise.reject(new DOMException('timed out', 'TimeoutError')))
    const result = await authOptions.callbacks!.signIn!({
      user: { email: `timeout${++seq}@dau.ac.in` } as never,
      account: { provider: 'google' } as never,
      profile: { hd: 'dau.ac.in', email_verified: true } as never, email: undefined, credentials: undefined,
    })
    expect(String(result)).toContain('ServerError')
    expect(warnSpy).toHaveBeenCalled()
  })

  it('signIn still turns a 404 into NotRegistered', async () => {
    fetchMock.mockImplementation(() => json({ detail: 'x' }, 404))
    const result = await authOptions.callbacks!.signIn!({
      user: { email: `nobody${++seq}@dau.ac.in` } as never,
      account: { provider: 'google' } as never,
      profile: { hd: 'dau.ac.in', email_verified: true } as never, email: undefined, credentials: undefined,
    })
    expect(String(result)).toContain('NotRegistered')
  })
})

describe('client auth & cookie security controls', () => {
  it('signs out on 401 when /api/auth/session is empty (expired session) and skips for guests', async () => {
    signOutMock.mockClear()
    vi.stubGlobal('window', { location: { href: '/dashboard' } })
    fetchMock
      .mockResolvedValueOnce(new Response('Unauthorized', { status: 401 }))
      .mockResolvedValueOnce(jsonResponse({}))

    await apiFetch('/api/timetable/me')
    expect(signOutMock).toHaveBeenCalledTimes(1)
    expect(window.location.href).toBe('/login')

    signOutMock.mockClear()
    fetchMock
      .mockResolvedValueOnce(new Response('Unauthorized', { status: 401 }))
      .mockResolvedValueOnce(jsonResponse({ user: { role: 'guest' } }))

    await apiFetch('/api/settings/llm-keys')
    expect(signOutMock).not.toHaveBeenCalled()
  })

  it('derives secure cookie mode from HTTPS URL or request protocol rather than NODE_ENV alone', () => {
    const prevUrl = process.env.NEXTAUTH_URL
    try {
      process.env.NEXTAUTH_URL = 'http://127.0.0.1:3000'
      expect(shouldUseSecureAuthCookies()).toBe(false)

      process.env.NEXTAUTH_URL = 'https://aura.dau.ac.in'
      expect(shouldUseSecureAuthCookies()).toBe(true)

      delete process.env.NEXTAUTH_URL
      expect(
        shouldUseSecureAuthCookies({
          nextUrl: { protocol: 'http:' },
          headers: { get: (k) => (k === 'x-forwarded-proto' ? 'https, http' : null) },
        }),
      ).toBe(true)
    } finally {
      if (prevUrl === undefined) delete process.env.NEXTAUTH_URL
      else process.env.NEXTAUTH_URL = prevUrl
    }
  })
})

describe('two-factor login holds the session back until a code is accepted', () => {
  const sessionCb = authOptions.callbacks!.session!
  const readUser = async (token: JWT) =>
    ((await sessionCb({ session: { user: { email: token.email }, expires: '' }, token } as never)) as
      { user: Record<string, unknown> }).user
  const update = (token: JWT, twoFactorTicket: unknown) =>
    jwt({ token, user: undefined, account: null, trigger: 'update', session: { twoFactorTicket } } as never)

  it('withholds role, ERP ID and admin rights, then gives them back for a ticket of this account and enrolment', async () => {
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body({ is_admin: true, two_factor: 'e1' })))
    let token = await callJwt(signedInToken(email))
    expect(await readUser(token)).toEqual({ email, name: undefined, role: 'guest', erpId: '', twoFactorPending: true })

    const refused = [
      undefined, 'e1', { enrolment: 'e1' },
      signTwoFactorTicket('someone.else@dau.ac.in', 'e1'),
      signInternalJwt({ role: 'admin', erpId: 'ADM9', email }),
    ]
    for (const ticket of refused) {
      token = await update(token, ticket)
      expect((await readUser(token)).twoFactorPending).toBe(true)
    }

    token = await update(token, signTwoFactorTicket(email, 'e1'))
    expect(await readUser(token)).toMatchObject({ role: 'admin', isAdmin: true, erpId: 'ADM9' })
    // Set up again since: what this session showed no longer counts.
    expect(isTwoFactorPending({ ...token, twoFactor: 'e2' })).toBe(true)
  })

  it('keeps the time of the Google sign-in, not of later visits', async () => {
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body()))
    vi.useFakeTimers({ now: Date.UTC(2027, 0, 5, 10) })
    const token = await jwt({ token: { email }, user: { email, role: 'admin', erpId: 'ADM9' }, account: null } as never)
    vi.setSystemTime(Date.UTC(2027, 0, 5, 12))
    expect((await readUser(await callJwt(token))).signedInAt).toBe(Date.UTC(2027, 0, 5, 10) / 1000)
    expect(verifyInternalJwt(signSessionInternalJwt(await readUser(token) as never)!).signedInAt).toBe(Date.UTC(2027, 0, 5, 10) / 1000)
  })

  it('leaves accounts without it alone', async () => {
    const email = freshEmail()
    fetchMock.mockImplementation(() => json(body()))
    expect(await readUser(await callJwt(signedInToken(email)))).toMatchObject({ role: 'admin', erpId: 'ADM9' })
  })
})

it.each([{ hd: 'other.edu', email_verified: true }, { hd: 'dau.ac.in', email_verified: false }, {}])('requires verified Google domain claims %j', async profile => {
  const result = await authOptions.callbacks!.signIn!({
    account: { provider: 'google' } as never, user: { email: 'test@dau.ac.in' } as never, profile: profile as never,
  })
  expect(result).toContain('DomainNotAllowed')
})
