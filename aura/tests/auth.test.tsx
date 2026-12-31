import { act, render, renderHook, screen, waitFor } from '@testing-library/react'
import type { Account, User } from 'next-auth'
import { useSession } from 'next-auth/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { Composer } from '../components/features/chat-ui/Composer'
import { useAuraChat } from '../hooks/use-aura-chat'
import { authOptions } from '../lib/auth/options'
import { jsonResponse, mockSessionValue, sseResponse } from './helpers/test-utils'

vi.mock('next-auth/react', () => ({ useSession: vi.fn() }))

describe('Domain restriction (only @dau.ac.in may sign in)', () => {
  it('rejects non-DAU emails instead of signing them in as guest', async () => {
    const user = { email: 'test@gmail.com' } as User & { role?: string }
    const signIn = authOptions.callbacks?.signIn
    expect(signIn).toBeDefined()

    const result = await signIn!({
      user,
      account: { provider: 'google' } as Account,
      profile: undefined,
      email: undefined,
      credentials: undefined,
    })

    expect(result).toBe('/login?error=DomainNotAllowed')
    expect(user.role).toBeUndefined()
  })
})

describe('Unauthenticated (guest) Composer rendering', () => {
  beforeEach(() => mockSessionValue(useSession, null))

  it('lets a guest with quota remaining type and send normally', () => {
    render(
      <Composer
        inputText=""
        setInputText={vi.fn()}
        loading={false}
        isRecording={false}
        isTranscribing={false}
        onSend={vi.fn()}
        onMicClick={vi.fn()}
        remainingQuota={3}
      />,
    )
    expect(screen.getByLabelText('Message AURA')).toBeInTheDocument()
    expect(screen.getByText('3 messages left')).toBeInTheDocument()
  })

  it('prompts a guest to sign in once their daily quota is exhausted', () => {
    render(
      <Composer
        inputText=""
        setInputText={vi.fn()}
        loading={false}
        isRecording={false}
        isTranscribing={false}
        onSend={vi.fn()}
        onMicClick={vi.fn()}
        remainingQuota={0}
      />,
    )
    expect(screen.getByRole('textbox', { name: 'Message AURA' })).toBeEnabled()
    expect(screen.getByText(/Cached public answers are still available/)).toBeInTheDocument()
    expect(screen.getByText('Sign in and add your own API key to ask more')).toBeInTheDocument()
  })
})

describe('useAuraChat 429 & quota handling', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    global.fetch = vi.fn()
  })

  it('handles 429 error and updates remainingQuota for a guest', async () => {
    mockSessionValue(useSession, null)
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat' ? new Response(null, { status: 429 }) : jsonResponse({ token: 'mock-token' }),
    )

    const { result } = renderHook(() => useAuraChat())
    expect(result.current.remainingQuota).toBe(3)

    await act(async () => {
      await result.current.handleSendMessage('Hello AURA!')
    })

    expect(result.current.remainingQuota).toBe(0)
    expect(result.current.errorMessage).toContain('question limit')
  })

  it('syncs remainingQuota to the server-authoritative count instead of trusting local decrement', async () => {
    mockSessionValue(useSession, null)
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat'
        ? sseResponse([
            { type: 'text-delta', delta: 'Hi!' },
            { type: 'quota', remaining: 1, limit: 3, ownKey: false },
          ])
        : jsonResponse({ token: 'mock-token' }),
    )

    const { result } = renderHook(() => useAuraChat())
    expect(result.current.remainingQuota).toBe(3)

    await act(async () => {
      await result.current.handleSendMessage('Hello AURA!')
    })

    expect(result.current.remainingQuota).toBe(1)
  })

  const signedIn = () =>
    mockSessionValue(useSession, 'student', { email: 'student@dau.ac.in', erpId: '123' })

  it("seeds a signed-in account's counter from the server before the first question", async () => {
    signedIn()
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/settings/llm-keys'
        ? jsonResponse({ quota: { limit: 3, remaining: 2, ownKey: false } })
        : jsonResponse({ token: 'mock-token' }),
    )

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.remainingQuota).toBe(2))
    expect(result.current.quotaHasOwnKey).toBe(false)
  })

  it('shows no counter for a signed-in account when the server cannot report one', async () => {
    signedIn()
    vi.mocked(global.fetch).mockImplementation(async () => new Response('nope', { status: 500 }))

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(global.fetch).toHaveBeenCalled())
    expect(result.current.remainingQuota).toBeNull()
  })

  it("locks a signed-in account at 0 on a genuine quota 429 and shows the server's explanation", async () => {
    signedIn()
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/chat') {
        return new Response(
          'Question limit reached (3/day). Add your own Gemini or Groq API key in Settings to ask more.',
          { status: 429 },
        )
      }
      if (url === '/api/settings/llm-keys') {
        return jsonResponse({ quota: { limit: 3, remaining: 1, ownKey: false } })
      }
      return jsonResponse({ token: 'mock-token' })
    })

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.remainingQuota).toBe(1))
    await act(async () => {
      await result.current.handleSendMessage('Hello AURA!')
    })

    expect(result.current.remainingQuota).toBe(0)
    expect(result.current.errorMessage).toContain('Add your own Gemini or Groq API key in Settings')
  })

  it.each([
    [429, { 'X-Quota-Scope': 'platform' }],
    [503, {}],
  ])('preserves the account allowance after a shared limit or provider failure (%s)', async (status, headers) => {
    signedIn()
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat'
        ? new Response('AURA is temporarily unavailable.', { status, headers })
        : jsonResponse({ quota: { limit: 3, remaining: 1, ownKey: false } }),
    )
    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.remainingQuota).toBe(1))
    await act(async () => {
      await result.current.handleSendMessage('What are the hostel fees?')
    })
    expect(result.current.remainingQuota).toBe(1)
    expect(result.current.errorMessage).toBeTruthy()
  })

  it("adopts the server's limit and key tier from the quota event", async () => {
    signedIn()
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat'
        ? sseResponse([
            { type: 'text-delta', delta: 'Hi!' },
            { type: 'quota', remaining: 19, limit: 20, ownKey: true },
          ])
        : jsonResponse({ quota: { limit: 3, remaining: 3, ownKey: false } }),
    )

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.remainingQuota).toBe(3))
    await act(async () => {
      await result.current.handleSendMessage('Hello AURA!')
    })

    expect(result.current.remainingQuota).toBe(19)
    expect(result.current.quotaHasOwnKey).toBe(true)
  })

  it('remembers the server-reported guest limit across reloads', async () => {
    mockSessionValue(useSession, null)
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat'
        ? sseResponse([
            { type: 'text-delta', delta: 'Hi!' },
            { type: 'quota', remaining: 4, limit: 5, ownKey: false },
          ])
        : jsonResponse({ token: 'mock-token' }),
    )

    const first = renderHook(() => useAuraChat())
    await act(async () => {
      await first.result.current.handleSendMessage('Hello AURA!')
    })
    expect(first.result.current.remainingQuota).toBe(4)
    first.unmount()

    const second = renderHook(() => useAuraChat())
    expect(second.result.current.remainingQuota).toBe(4)
  })
})

describe('Composer when the daily limit is reached', () => {
  const exhausted = (props: { quotaHasOwnKey?: boolean }) => {
    mockSessionValue(useSession, 'student', { email: 'student@dau.ac.in', erpId: '123' })
    render(
      <Composer
        inputText=""
        setInputText={vi.fn()}
        loading={false}
        isRecording={false}
        isTranscribing={false}
        onSend={vi.fn()}
        onMicClick={vi.fn()}
        remainingQuota={0}
        {...props}
      />,
    )
  }

  it('points a signed-in user without a key at Settings', () => {
    exhausted({ quotaHasOwnKey: false })
    expect(screen.getByRole('link', { name: 'Add your own API key to ask more' })).toHaveAttribute(
      'href',
      '/settings/api-keys',
    )
  })

  it('does not offer a key to someone already on the higher tier', () => {
    exhausted({ quotaHasOwnKey: true })
    expect(screen.queryByRole('link', { name: /API key/ })).toBeNull()
    expect(screen.getByText(/resets at 5:30 AM IST/)).toBeInTheDocument()
  })

  it('still names the helplines, because no message can be sent', () => {
    exhausted({})
    expect(screen.getByRole('link', { name: '112' })).toHaveAttribute('href', 'tel:112')
    expect(screen.getByRole('link', { name: '14416' })).toHaveAttribute('href', 'tel:14416')
  })
})
