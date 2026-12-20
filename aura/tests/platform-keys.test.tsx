import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { LlmKeyEntry, LlmKeysResponse } from '../lib/llm-keys-types'
import { jsonRequest, jsonResponse, makeUserSession } from './helpers/test-utils'

const session = vi.hoisted(() => ({ current: null as unknown }))
vi.mock('next-auth', () => ({ getServerSession: vi.fn(async () => session.current) }))
vi.mock('@/lib/auth/options', () => ({ authOptions: {} }))
const signJwt = vi.hoisted(() => vi.fn<(claims: { role: string }) => string>(() => 'signed-jwt'))
vi.mock('@/lib/auth/internal-jwt', () => ({ signInternalJwt: signJwt }))

import { GET } from '../app/api/admin/llm-keys/route'
import { POST } from '../app/api/admin/llm-keys/[provider]/route'
import { DELETE, PATCH } from '../app/api/admin/llm-keys/[provider]/[keyId]/route'
import { GET as getAccess } from '../app/api/admin/users/access/route'
import { GET as getOwnKeys } from '../app/api/settings/llm-keys/route'
import { WorkspaceShell } from '../components/ui/workspace-shell'
import { PlatformKeysManager } from '../components/features/dashboard/PlatformKeysManager'

const KEY = 'gsk_fake-shared-key-0123456789wxyz'

function entry(id: string, over: Partial<LlmKeyEntry> = {}): LlmKeyEntry {
  return {
    id, provider: 'groq', label: id, hint: 'wxyz', isActive: true, isPrimary: false, priority: 0,
    promptTokens: 0, completionTokens: 0, totalTokens: 0, requestCount: 0, todayTokens: 0, todayRequests: 0,
    dailyTokenLimit: null, lastUsedAt: null, lastError: null, createdAt: null, updatedAt: null, ...over,
  }
}

function state(entries: LlmKeyEntry[], over: Partial<LlmKeysResponse> = {}): LlmKeysResponse {
  const active = entries.filter((e) => e.isActive).length
  const none = {
    keyCount: 0, activeKeyCount: 0, todayTokens: 0, todayRequests: 0, totalTokens: 0,
    promptTokens: 0, completionTokens: 0, totalRequests: 0,
  }
  return {
    keys: {
      groq: { set: entries.length > 0, hint: entries[0]?.hint ?? null, updatedAt: null },
      gemini: { set: false, hint: null, updatedAt: null },
    },
    entries,
    usage: {
      ...none, totalKeyCount: entries.length,
      byProvider: { groq: { ...none, keyCount: entries.length, activeKeyCount: active }, gemini: none },
    },
    quota: null,
    platformFallback: true,
    storageReady: true,
    platform: {
      serverKeys: { groq: 1, gemini: 0 },
      dailyQuestions: { limit: 180 * (active + 1), remaining: 170, perKey: 180 },
    },
    ...over,
  }
}

describe('/api/admin/llm-keys proxy', () => {
  const params = (provider: string, keyId = 'key_1') => ({ params: Promise.resolve({ provider, keyId }) })

  beforeEach(() => {
    global.fetch = vi.fn(async () => jsonResponse({ keys: {} })) as typeof fetch
  })

  it.each([null, 'student', 'faculty', 'guest'] as const)('refuses %s without calling the backend', async (role) => {
    session.current = role && makeUserSession(role, { erpId: '1' })
    const body = jsonRequest('http://x', { apiKey: KEY }, 'POST')
    for (const res of [
      await GET(),
      await POST(body, params('groq')),
      await PATCH(jsonRequest('http://x', { isActive: false }, 'PATCH'), params('groq')),
      await DELETE(new Request('http://x'), params('groq')),
    ]) {
      expect([401, 403]).toContain(res.status)
    }
    expect(global.fetch).not.toHaveBeenCalled()
  })

  it('sends an admin\'s changes to the shared-key endpoints', async () => {
    session.current = makeUserSession('admin', { erpId: 'ADMIN1' })
    await POST(jsonRequest('http://x', { apiKey: KEY, label: ' Lab ' }, 'POST'), params('groq'))
    await DELETE(new Request('http://x'), params('groq'))
    const [add, remove] = vi.mocked(global.fetch).mock.calls
    expect(String(add[0])).toMatch(/\/admin\/llm-keys\/groq\/entries$/)
    expect(JSON.parse(String(add[1]?.body))).toEqual({ apiKey: KEY, label: 'Lab' })
    expect(String(remove[0])).toMatch(/\/admin\/llm-keys\/groq\/entries\/key_1$/)
  })
})

describe('a student who is also an admin', () => {
  beforeEach(() => {
    signJwt.mockClear()
    global.fetch = vi.fn(async () => jsonResponse({ keys: {} })) as typeof fetch
    session.current = makeUserSession('student', { isAdmin: true })
  })

  it('manages shared keys as admin, and their own keys as a student', async () => {
    expect((await GET()).status).toBe(200)
    expect((await getOwnKeys()).status).toBe(200)
    expect(signJwt.mock.calls.map(([claims]) => claims.role)).toEqual(['admin', 'student'])
  })

  it('opens the other admin routes', async () => {
    expect((await getAccess()).status).toBe(200)
    session.current = makeUserSession('student')
    expect((await getAccess()).status).toBe(403)
  })

  it('sees an Admin link beside their own dashboard, others do not', () => {
    const { rerender } = render(<WorkspaceShell title="t" section="dashboard" showAdminLink>x</WorkspaceShell>)
    const links = screen.getAllByRole('link', { name: 'Admin' })
    expect(links.length).toBeGreaterThan(0)
    for (const link of links) expect(link).toHaveAttribute('href', '/dashboard/admin')
    rerender(<WorkspaceShell title="t" section="dashboard">x</WorkspaceShell>)
    expect(screen.queryByRole('link', { name: 'Admin' })).toBeNull()
  })
})

describe('Admin > Shared API Keys', () => {
  function mockServer(entries: LlmKeyEntry[]) {
    let current = entries
    global.fetch = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === 'POST') current = [...current, entry(`key_${current.length + 1}`)]
      if (init?.method === 'DELETE') current = current.slice(1)
      return jsonResponse(state(current, init?.method === 'POST' ? { verified: true } : {}))
    }) as typeof fetch
  }

  it('adds several keys one after another and never overwrites one', async () => {
    mockServer([])
    render(<PlatformKeysManager />)
    for (const n of [1, 2, 3]) {
      const input = await screen.findByLabelText(n === 1 ? 'API key' : 'Add another key')
      fireEvent.change(input, { target: { value: KEY + n } })
      fireEvent.submit(input.closest('form')!)
      await screen.findByText(`key_${n}`)
    }
    const writes = vi.mocked(global.fetch).mock.calls.filter(([, init]) => init?.method)
    expect(writes.map(([url, init]) => `${init?.method} ${url}`)).toEqual(
      Array(3).fill('POST /api/admin/llm-keys/groq'),
    )
    expect(screen.getByText('170 of 720')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Replace primary' })).toBeNull()
  })

  it('removes the last key through its own entry', async () => {
    mockServer([entry('key_1')])
    render(<PlatformKeysManager />)
    fireEvent.click(await screen.findByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(screen.queryByText('key_1')).toBeNull())
    expect(String(vi.mocked(global.fetch).mock.calls.at(-1)![0])).toBe('/api/admin/llm-keys/groq/key_1')
  })
})
