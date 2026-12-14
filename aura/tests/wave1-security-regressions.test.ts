// @vitest-environment node
import { beforeEach, describe, expect, it, vi } from 'vitest'

const state = vi.hoisted(() => ({
  session: { user: { role: 'admin', erpId: 'ADM1', department: 'ICT', email: 'a@dau.ac.in' } } as unknown,
  signOut: vi.fn(async () => {}),
}))

vi.mock('next-auth', () => ({ getServerSession: vi.fn(async () => state.session) }))
vi.mock('next-auth/react', () => ({ signOut: state.signOut }))
vi.mock('@/lib/auth/options', () => ({ authOptions: {} }))
vi.mock('@/lib/auth/internal-jwt', () => {
  const signInternalJwt = vi.fn(() => 'signed-jwt')
  return {
    signInternalJwt,
    signSessionInternalJwt: vi.fn((u: { erpId?: string | null; role?: string } | null | undefined) =>
      u?.erpId && u?.role ? signInternalJwt() : null,
    ),
  }
})
vi.mock('@/lib/toast', () => ({ toastError: vi.fn() }))

import { POST as speechPost } from '../app/api/speech/route'
import { POST as pushSubscribePost } from '../app/api/push/subscribe/route'
import { GET as getUserBindings } from '../app/api/admin/users/[erpId]/bindings/route'
import { DELETE as deleteBinding } from '../app/api/admin/bindings/[bindingId]/route'
import { GET as getQueryDetail } from '../app/api/admin/queries/[id]/route'
import { apiFetch } from '../lib/auth-client'
import { shouldUseSecureAuthCookies } from '../lib/auth/guest-identity'

describe('Wave 1 frontend security regressions', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    state.session = { user: { role: 'admin', erpId: 'ADM1', department: 'ICT', email: 'a@dau.ac.in' } }
    global.fetch = vi.fn(async () => Response.json({ ok: true, text: 'hello' })) as typeof fetch
  })

  it('strips codec parameters from browser audio MIME types in /api/speech', async () => {
    for (const [mime, name] of [
      ['audio/webm;codecs=opus', 'recording.webm'],
      ['audio/ogg;codecs=opus', 'recording.ogg'],
    ] as const) {
      const form = new FormData()
      const blob = new Blob(['audio-bytes'], { type: mime })
      form.append('audio', blob, name)

      const res = await speechPost(
        new Request('http://localhost:3000/api/speech', { method: 'POST', body: form }),
      )
      expect(res.status).toBe(200)
    }
    expect(global.fetch).toHaveBeenCalledTimes(2)

    const badForm = new FormData()
    badForm.append('audio', new Blob(['audio-bytes'], { type: 'audio/aac' }), 'recording.aac')
    const badRes = await speechPost(
      new Request('http://localhost:3000/api/speech', { method: 'POST', body: badForm }),
    )
    expect(badRes.status).toBe(400)
  })

  it('calls logout on 401 when /api/auth/session is empty (expired session) and skips for guests', async () => {
    global.fetch = vi
      .fn()
      .mockResolvedValueOnce(new Response('Unauthorized', { status: 401 }))
      .mockResolvedValueOnce(Response.json({})) as typeof fetch

    await apiFetch('/api/timetable/me')
    expect(state.signOut).toHaveBeenCalledTimes(1)

    vi.clearAllMocks()
    global.fetch = vi
      .fn()
      .mockResolvedValueOnce(new Response('Unauthorized', { status: 401 }))
      .mockResolvedValueOnce(Response.json({ user: { role: 'guest' } })) as typeof fetch

    await apiFetch('/api/settings/llm-keys')
    expect(state.signOut).not.toHaveBeenCalled()
  })

  it('rejects path traversal on admin BFF routes while permitting dotted faculty ERP IDs', async () => {
    const badErp = await getUserBindings(
      new Request('http://localhost/api/admin/users/..%2Fetc/bindings'),
      { params: Promise.resolve({ erpId: '../etc' }) },
    )
    expect(badErp.status).toBe(400)

    const badBinding = await deleteBinding(
      new Request('http://localhost/api/admin/bindings/bad', { method: 'DELETE' }),
      { params: Promise.resolve({ bindingId: '../secret' }) },
    )
    expect(badBinding.status).toBe(400)

    const badQuery = await getQueryDetail(
      new Request('http://localhost/api/admin/queries/bad'),
      { params: Promise.resolve({ id: '../secret' }) },
    )
    expect(badQuery.status).toBe(400)
    expect(global.fetch).not.toHaveBeenCalled()

    const dottedFaculty = await getUserBindings(
      new Request('http://localhost/api/admin/users/FAC_ABHIJIT.M/bindings'),
      { params: Promise.resolve({ erpId: 'FAC_ABHIJIT.M' }) },
    )
    expect(dottedFaculty.status).toBe(200)
    expect(String(vi.mocked(global.fetch).mock.calls[0][0])).toContain('/admin/users/FAC_ABHIJIT.M/bindings')
  })

  it('rejects SSRF push endpoints in /api/push/subscribe', async () => {
    const badRes = await pushSubscribePost(
      new Request('http://localhost:3000/api/push/subscribe', {
        method: 'POST',
        body: JSON.stringify({
          endpoint: 'http://127.0.0.1:8000/internal',
          keys: { p256dh: 'abc', auth: 'def' },
        }),
      }),
    )
    expect(badRes.status).toBe(400)
    expect(global.fetch).not.toHaveBeenCalled()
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
