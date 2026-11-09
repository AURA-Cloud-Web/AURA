import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { useSession } from 'next-auth/react'
import { useAuraChat } from '../hooks/use-aura-chat'
import { chatStorageKeys } from '../lib/auth/chat-storage'

vi.mock('next-auth/react', () => ({ useSession: vi.fn() }))

function session(erpId: string, guest = false) {
  vi.mocked(useSession).mockReturnValue({
    data: { user: { erpId, role: guest ? 'guest' : 'student', ...(guest ? {} : { email: `${erpId}@dau.ac.in` }) }, expires: '2099-01-01' },
    status: 'authenticated', update: vi.fn(),
  })
}

const thread = (content: string) => ({ id: content, title: content, updatedAt: 1, messages: [{ role: 'user', content }] })

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  global.fetch = vi.fn(async () => Response.json({ threads: [] }))
})

it('isolates stored messages, profiles and saves when switching accounts', async () => {
  const a = chatStorageKeys('account:A')
  const b = chatStorageKeys('account:B')
  localStorage.setItem(a.threads, JSON.stringify([thread('A private text')]))
  localStorage.setItem(a.profile, JSON.stringify({ name: 'Alice', program: '', year: '', interests: '' }))
  session('A')
  const { result, rerender } = renderHook(() => useAuraChat())
  await waitFor(() => expect(result.current.messages[0]?.content).toBe('A private text'))
  session('B')
  rerender()
  await waitFor(() => expect(result.current.hasHydrated).toBe(true))
  expect(result.current.messages).toEqual([])
  expect(result.current.threads).toEqual([])
  expect(result.current.studentProfile.name).toBe('')
  expect(localStorage.getItem(b.threads)).not.toContain('A private text')
  expect(localStorage.getItem(a.threads)).toContain('A private text')
  await act(async () => result.current.saveProfile({ name: 'Bob', program: '', year: '', interests: '' }))
  expect(localStorage.getItem(b.profile)).toContain('Bob')
  expect(localStorage.getItem(a.profile)).toContain('Alice')
})

it('does not show a signed-in users transcript to a newly created guest', async () => {
  localStorage.setItem(chatStorageKeys('account:A').threads, JSON.stringify([thread('A private text')]))
  session('A')
  const { result, rerender } = renderHook(() => useAuraChat())
  await waitFor(() => expect(result.current.messages).toHaveLength(1))
  session('GUEST-new', true)
  rerender()
  expect(result.current.messages).toEqual([])
  expect(result.current.threads).toEqual([])
})

it('ignores unowned legacy records and waits for session resolution', async () => {
  localStorage.setItem('aura-threads-v2', JSON.stringify([thread('Unowned text')]))
  localStorage.setItem(chatStorageKeys('account:A').threads, JSON.stringify([thread('A private text')]))
  vi.mocked(useSession).mockReturnValue({ data: null, status: 'loading', update: vi.fn() })
  const { result, rerender } = renderHook(() => useAuraChat())
  expect(result.current.hasHydrated).toBe(false)
  expect(result.current.messages).toEqual([])
  session('A')
  rerender()
  await waitFor(() => expect(result.current.messages[0]?.content).toBe('A private text'))
  expect(result.current.threads.map(t => t.title)).not.toContain('Unowned text')
})

it('discards history responses from a previous identity', async () => {
  let complete: ((value: Response) => void) | undefined
  global.fetch = vi.fn((input) => String(input) === '/api/auth/history'
    ? new Promise<Response>(resolve => { complete = resolve })
    : Promise.resolve(Response.json({})))
  session('A')
  const { result, rerender } = renderHook(() => useAuraChat())
  await waitFor(() => expect(complete).toBeDefined())
  const completeA = complete!
  session('B')
  rerender()
  await act(async () => completeA(Response.json({ threads: [thread('A server text')] })))
  expect(result.current.messages).toEqual([])
  expect(result.current.threads).toEqual([])
})

it('never uploads the previous accounts threads under the new session', async () => {
  localStorage.setItem(chatStorageKeys('account:A').threads, JSON.stringify([thread('A private text')]))
  global.fetch = vi.fn(async (input) => String(input) === '/api/chat'
    ? new Response('data: {"type":"text-delta","delta":"New answer"}\n\ndata: [DONE]\n\n', { headers: { 'Content-Type': 'text/event-stream' } })
    : Response.json({ threads: [] }))
  session('A')
  const { result, rerender } = renderHook(() => useAuraChat())
  await waitFor(() => expect(result.current.messages).toHaveLength(1))
  session('B')
  rerender()
  await act(async () => result.current.handleSendMessage('B question'))
  const saves = vi.mocked(fetch).mock.calls.filter(([url, init]) => String(url) === '/api/auth/history' && init?.method === 'POST')
  expect(saves.length).toBeGreaterThan(0)
  for (const [, init] of saves) {
    expect(init!.body).not.toContain('A private text')
    expect(JSON.parse(init!.body as string).email).toBe('B@dau.ac.in')
  }
})
