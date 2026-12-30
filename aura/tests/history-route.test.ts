import { beforeEach, expect, it, vi } from 'vitest'
import { jsonRequest, jsonResponse, makeUserSession } from './helpers/test-utils'

const state = vi.hoisted(() => ({ session: null as unknown }))
vi.mock('next-auth', () => ({ getServerSession: async () => state.session }))
vi.mock('@/lib/auth/options', () => ({ authOptions: {} }))
vi.mock('@/lib/auth/internal-jwt', () => ({ signInternalJwt: vi.fn(() => 'session-bound-token'), signSessionInternalJwt: vi.fn(() => 'session-bound-token') }))

import { GET, PATCH, POST } from '../app/api/auth/history/route'
import { DELETE as DELETE_MEMORY } from '../app/api/memory/route'
import { PUT as PUT_PROFILE } from '../app/api/profile/personal/route'
import { signInternalJwt } from '../lib/auth/internal-jwt'

beforeEach(() => {
  vi.clearAllMocks()
  state.session = makeUserSession('student', { email: 'a@dau.ac.in', erpId: 'A' })
  global.fetch = vi.fn(async () => jsonResponse({ threads: [], ok: true }))
})

const post = (body: unknown) => POST(jsonRequest('http://localhost/api/auth/history', body))

it('binds history to the authenticated identity rather than body email', async () => {
  expect((await post({ email: 'b@dau.ac.in', threads: [], clientSyncAt: 1 })).status).toBe(200)
  expect(signInternalJwt).toHaveBeenCalledWith(expect.objectContaining({ email: 'a@dau.ac.in', erpId: 'A' }))
  const [, init] = vi.mocked(fetch).mock.calls[0]
  expect(JSON.parse(init!.body as string)).toEqual({ threads: [], clientSyncAt: 1 })
})

it.each([null, { user: { erpId: 'GUEST', role: 'guest' } }])('rejects unauthenticated history access', async session => {
  state.session = session
  expect((await GET()).status).toBe(401)
  expect((await post({ threads: [] })).status).toBe(401)
  expect(fetch).not.toHaveBeenCalled()
})

it('does not acknowledge a backend write failure', async () => {
  global.fetch = vi.fn(async () => new Response(null, { status: 503 }))
  expect((await post({ threads: [] })).status).toBe(503)
})

it('preserves stale-write rejection', async () => {
  global.fetch = vi.fn(async () => new Response(null, { status: 409 }))
  const response = await post({ threads: [], clientSyncAt: 1 })
  expect(response.status).toBe(409)
  expect(await response.json()).toEqual({ ok: false, reason: 'stale' })
})

it('preserves failure markers through server history sync', async () => {
  const threads = [{ id: 't', title: 'Failed', messages: [{ role: 'assistant', content: 'partial', is_error: true }] }]
  expect((await post({ threads, clientSyncAt: 1 })).status).toBe(200)
  const [, init] = vi.mocked(fetch).mock.calls[0]
  expect(JSON.parse(init!.body as string).threads[0].messages[0].is_error).toBe(true)
})

it('keeps the error code that decides whether Retry is offered', async () => {
  const message = { role: 'assistant', content: 'partial', is_error: true, error_code: 'RAG_PIPELINE_ERROR' }
  expect((await post({ threads: [{ id: 't', title: 'Failed', messages: [message] }], clientSyncAt: 1 })).status).toBe(200)
  const [, init] = vi.mocked(fetch).mock.calls[0]
  expect(JSON.parse(init!.body as string).threads[0].messages[0].error_code).toBe('RAG_PIPELINE_ERROR')
})

it('rejects invalid snapshots before calling persistence', async () => {
  expect((await post({ threads: [{ id: 'broken', title: 'invalid' }] })).status).toBe(400)
  expect(fetch).not.toHaveBeenCalled()
})

it('passes on which chats are gone, for the signed-in account only', async () => {
  const patch = (body: unknown) => PATCH(jsonRequest('http://localhost/api/auth/history', body))
  global.fetch = vi.fn(async () => jsonResponse({ threads: [], deletedIds: ['x'], clearedAt: 5 }))
  expect(await (await GET()).json()).toEqual({ threads: [], deletedIds: ['x'], clearedAt: 5 })

  expect((await patch({ deletedIds: ['x'], clearedAt: 5, email: 'b@dau.ac.in' })).status).toBe(200)
  const [, init] = vi.mocked(fetch).mock.calls[1]
  expect(init!.method).toBe('PATCH')
  expect(JSON.parse(init!.body as string)).toEqual({ deletedIds: ['x'], clearedAt: 5 })
  expect((await patch({ deletedIds: 'x' })).status).toBe(400)

  global.fetch = vi.fn(async () => new Response(null, { status: 503 }))
  expect((await patch({ clearedAt: 5 })).status).toBe(503)
  state.session = { user: { erpId: 'GUEST', role: 'guest' } }
  expect((await patch({ clearedAt: 5 })).status).toBe(401)
})

it('rejects delayed writes and deletes from the account that is no longer signed in', async () => {
  const request = (path: string, method: string, body?: unknown) => new Request(`http://localhost${path}`, {
    method,
    headers: { 'Content-Type': 'application/json', 'X-AURA-Account': 'b@dau.ac.in' },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  })
  expect((await POST(request('/api/auth/history', 'POST', { threads: [] }))).status).toBe(409)
  expect((await PATCH(request('/api/auth/history', 'PATCH', { clearedAt: 42 }))).status).toBe(409)
  expect((await DELETE_MEMORY(request('/api/memory?all=1', 'DELETE'))).status).toBe(409)
  expect((await PUT_PROFILE(request('/api/profile/personal', 'PUT', { profile: { name: 'B' } }))).status).toBe(409)
  expect(fetch).not.toHaveBeenCalled()
})

it('accepts a matching request assertion without using it as the signed identity', async () => {
  const req = new Request('http://localhost/api/auth/history', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json', 'X-AURA-Account': 'A@DAU.AC.IN' },
    body: JSON.stringify({ clearedAt: 42 }),
  })
  expect((await PATCH(req)).status).toBe(200)
  expect(signInternalJwt).toHaveBeenCalledWith(expect.objectContaining({ email: 'a@dau.ac.in' }))
})
