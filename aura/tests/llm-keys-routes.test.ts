import { beforeEach, describe, expect, it, vi } from 'vitest'

const session = vi.hoisted(() => ({ current: null as unknown }))
const signInternalJwt = vi.hoisted(() => vi.fn<(payload: unknown) => string>(() => 'signed-jwt'))

vi.mock('next-auth', () => ({ getServerSession: vi.fn(async () => session.current) }))
vi.mock('@/lib/auth/options', () => ({ authOptions: {} }))
vi.mock('@/lib/auth/internal-jwt', () => ({ signInternalJwt }))

import { GET } from '../app/api/settings/llm-keys/route'
import { DELETE, PUT } from '../app/api/settings/llm-keys/[provider]/route'

const SECRET = 'AIzaSy-super-secret-key-0123456789'
const student = {
  user: { role: 'student', erpId: '22001', email: 'a@dau.ac.in', department: 'ICT' },
}

const params = (provider: string) => ({ params: Promise.resolve({ provider }) })
const put = (provider: string, body: unknown) =>
  PUT(
    new Request('http://x/api/settings/llm-keys/' + provider, {
      method: 'PUT',
      body: typeof body === 'string' ? body : JSON.stringify(body),
    }),
    params(provider),
  )

describe('/api/settings/llm-keys proxy', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    session.current = student
    global.fetch = vi.fn(async () => Response.json({ keys: {}, quota: null })) as typeof fetch
  })

  it('refuses anonymous visitors without calling the backend', async () => {
    session.current = null
    expect((await GET()).status).toBe(401)
    expect((await put('gemini', { apiKey: SECRET })).status).toBe(401)
    expect(global.fetch).not.toHaveBeenCalled()
  })

  it('forwards GET as the signed-in user, including email so quota uses the chat bucket', async () => {
    const res = await GET()
    expect(res.status).toBe(200)
    const [url, init] = vi.mocked(global.fetch).mock.calls[0]
    expect(String(url)).toMatch(/\/user\/llm-keys$/)
    expect((init as RequestInit).method).toBe('GET')
    expect((init as RequestInit).headers).toMatchObject({ Authorization: 'Bearer signed-jwt' })
    expect(signInternalJwt).toHaveBeenCalledWith(
      expect.objectContaining({ role: 'student', erpId: '22001', email: 'a@dau.ac.in' }),
    )
  })

  it('rejects an unknown provider before reaching the backend', async () => {
    expect((await put('openai', { apiKey: SECRET })).status).toBe(404)
    expect((await DELETE(new Request('http://x'), params('openai'))).status).toBe(404)
    expect(global.fetch).not.toHaveBeenCalled()
  })

  it.each([
    ['invalid JSON', 'not json'],
    ['a missing key', {}],
    ['a non-string key', { apiKey: 12345 }],
    ['an oversized key', { apiKey: 'k'.repeat(513) }],
  ])('rejects %s with 400', async (_name, body) => {
    expect((await put('gemini', body)).status).toBe(400)
    expect(global.fetch).not.toHaveBeenCalled()
  })

  it('sends only the apiKey to the matching backend path', async () => {
    const res = await put('groq', { apiKey: SECRET, extra: 'ignored' })
    expect(res.status).toBe(200)
    const [url, init] = vi.mocked(global.fetch).mock.calls[0]
    expect(String(url)).toMatch(/\/user\/llm-keys\/groq$/)
    expect((init as RequestInit).method).toBe('PUT')
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ apiKey: SECRET })
    expect((init as RequestInit).headers).toMatchObject({ 'Content-Type': 'application/json' })
  })

  it('forwards DELETE', async () => {
    await DELETE(new Request('http://x'), params('gemini'))
    const [url, init] = vi.mocked(global.fetch).mock.calls[0]
    expect(String(url)).toMatch(/\/user\/llm-keys\/gemini$/)
    expect((init as RequestInit).method).toBe('DELETE')
  })

  it('relays the backend explanation and status, never echoing the key', async () => {
    global.fetch = vi.fn(async () =>
      Response.json({ detail: 'The provider rejected this key.' }, { status: 422 }),
    ) as typeof fetch
    const res = await put('gemini', { apiKey: SECRET })
    expect(res.status).toBe(422)
    const text = await res.text()
    expect(JSON.parse(text)).toEqual({ error: 'The provider rejected this key.' })
    expect(text).not.toContain(SECRET)
  })

  it('falls back to a generic message when the backend error has no usable detail', async () => {
    global.fetch = vi.fn(async () => new Response('<html>oops</html>', { status: 500 })) as typeof fetch
    const res = await put('gemini', { apiKey: SECRET })
    expect(res.status).toBe(500)
    expect(await res.json()).toEqual({ error: 'Could not update your API keys.' })
  })

  it('returns 502 when the backend is unreachable and never logs the key', async () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {})
    global.fetch = vi.fn(async () => {
      throw new Error(`connect ECONNREFUSED while sending ${SECRET}`)
    }) as typeof fetch
    const res = await put('gemini', { apiKey: SECRET })
    expect(res.status).toBe(502)
    expect(JSON.stringify(errors.mock.calls)).not.toContain(SECRET)
    errors.mockRestore()
  })
})
