import { render, screen, renderHook, act, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import type { Account, User } from 'next-auth'
import { Composer } from '../components/features/chat-ui/Composer'
import { useAuraChat } from '../hooks/use-aura-chat'
import { authOptions } from '../lib/auth/options'
import { useSession } from 'next-auth/react'

vi.mock('next-auth/react', () => ({
  useSession: vi.fn(),
}))

describe('Domain restriction (only @dau.ac.in may sign in)', () => {
  it('rejects non-DAU emails instead of signing them in as guest', async () => {
    const user = { email: 'test@gmail.com' } as User & { role?: string }
    const account = { provider: 'google' } as Account
    const signIn = authOptions.callbacks?.signIn
    expect(signIn).toBeDefined()

    const result = await signIn!({
      user,
      account,
      profile: undefined,
      email: undefined,
      credentials: undefined,
    })

    // Non-@dau.ac.in Google accounts (including @daiict.ac.in and personal
    // Gmail) are redirected to the login page instead of being let in as
    // guest — guest access is now anonymous/no-login only.
    expect(result).toBe('/login?error=DomainNotAllowed')
    expect(user.role).toBeUndefined()
  })
})

describe('Unauthenticated (guest) Composer rendering', () => {
  it('lets a guest with quota remaining type and send normally', () => {
    vi.mocked(useSession).mockReturnValue({
      data: null,
      status: 'unauthenticated',
      update: vi.fn(),
    })

    render(
      <Composer
        inputText=""
        setInputText={vi.fn()}
        loading={false}
        isRecording={false}
        isTranscribing={false}
        onSend={vi.fn()}
        onMicClick={vi.fn()}
        remainingQuota={10}
      />
    )

    // Guests get a normal composer, not a sign-in wall — quota is enforced
    // separately (see server/rag/pipeline/rate_limiter.py), not by blocking
    // input outright.
    expect(screen.getByLabelText('Message AURA')).toBeInTheDocument()
    expect(screen.getByText('10 messages left')).toBeInTheDocument()
  })

  it('prompts a guest to sign in once their daily quota is exhausted', () => {
    vi.mocked(useSession).mockReturnValue({
      data: null,
      status: 'unauthenticated',
      update: vi.fn(),
    })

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
      />
    )

    expect(screen.getByRole('textbox', { name: 'Message AURA' })).toBeEnabled()
    expect(screen.getByText(/Cached public answers are still available/)).toBeInTheDocument()
    expect(screen.getByText('Sign in and add your own API key to ask more')).toBeInTheDocument()
  })
})

describe('useAuraChat 429 handling', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    global.fetch = vi.fn()
  })

  it('handles 429 error and updates remainingQuota for a guest', async () => {
    // No session at all — anonymous guest, tracked via the local
    // "aura-quota-guest" mirror of the server-enforced daily guest quota.
    vi.mocked(useSession).mockReturnValue({
      data: null,
      status: 'unauthenticated',
      update: vi.fn(),
    })

    const mockFetch = vi.mocked(global.fetch)
    mockFetch.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/chat') {
        return new Response(null, { status: 429 })
      }
      return Response.json({ token: 'mock-token' })
    })

    const { result } = renderHook(() => useAuraChat())

    // Initial quota for an anonymous guest: the low (no personal API key) tier.
    expect(result.current.remainingQuota).toBe(3)

    // Send a message to trigger fetch
    await act(async () => {
      await result.current.handleSendMessage("Hello AURA!")
    })

    // After 429, quota should be 0 and errorMessage should be set
    expect(result.current.remainingQuota).toBe(0)
    expect(result.current.errorMessage).toContain("question limit")
  })

  it('syncs remainingQuota to the server-authoritative count instead of trusting the local decrement', async () => {
    // Regression test: the client used to maintain its own optimistic
    // countdown and only found out about the real server-side count when
    // it eventually got a 429. If server-side usage was already ahead of
    // what the client had locally tracked (e.g. the same guest cookie used
    // elsewhere), the UI would show "quota reached" far earlier than the real
    // allowance. The server now reports its true remaining count on
    // every response (a "quota" SSE event / X-Quota-Remaining), and the
    // client must adopt that value rather than its own guess.
    vi.mocked(useSession).mockReturnValue({
      data: null,
      status: 'unauthenticated',
      update: vi.fn(),
    })

    const mockFetch = vi.mocked(global.fetch)
    mockFetch.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/chat') {
        // Server has already used 2 of this guest's questions elsewhere —
        // it reports 1 remaining even though the client still thinks 3.
        const body =
          'data: {"type":"text-delta","delta":"Hi!"}\n\n' +
          'data: {"type":"quota","remaining":1,"limit":3,"ownKey":false}\n\n' +
          'data: [DONE]\n\n'
        return new Response(body, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        })
      }
      return Response.json({ token: 'mock-token' })
    })

    const { result } = renderHook(() => useAuraChat())
    expect(result.current.remainingQuota).toBe(3)

    await act(async () => {
      await result.current.handleSendMessage("Hello AURA!")
    })

    // The client adopts the server's true count (1), not 3 - 1 = 2.
    expect(result.current.remainingQuota).toBe(1)
  })

  const signedIn = () =>
    vi.mocked(useSession).mockReturnValue({
      data: {
        user: { email: 'student@dau.ac.in', role: 'student', erpId: '123' },
        expires: '9999-12-31T23:59:59.999Z',
      },
      status: 'authenticated',
      update: vi.fn(),
    })

  it('seeds a signed-in account\'s counter from the server before the first question', async () => {
    signedIn()
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) => {
      if (String(input) === '/api/settings/llm-keys') {
        return Response.json({ quota: { limit: 3, remaining: 2, ownKey: false } })
      }
      return Response.json({ token: 'mock-token' })
    })

    const { result } = renderHook(() => useAuraChat())

    await waitFor(() => expect(result.current.remainingQuota).toBe(2))
    expect(result.current.quotaHasOwnKey).toBe(false)
  })

  it('shows no counter for a signed-in account when the server cannot report one', async () => {
    signedIn()
    vi.mocked(global.fetch).mockImplementation(async () => new Response('nope', { status: 500 }))

    const { result } = renderHook(() => useAuraChat())

    // Unknown (or an exempted role): never blocks sending.
    await waitFor(() => expect(global.fetch).toHaveBeenCalled())
    expect(result.current.remainingQuota).toBeNull()
  })

  it('locks a signed-in account at 0 on a genuine quota 429 and shows the server\'s explanation', async () => {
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
        return Response.json({ quota: { limit: 3, remaining: 1, ownKey: false } })
      }
      return Response.json({ token: 'mock-token' })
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
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) => {
      if (String(input) === '/api/chat') {
        return new Response('AURA is temporarily unavailable.', { status, headers })
      }
      return Response.json({ quota: { limit: 3, remaining: 1, ownKey: false } })
    })
    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.remainingQuota).toBe(1))
    await act(async () => {
      await result.current.handleSendMessage('What are the hostel fees?')
    })
    expect(result.current.remainingQuota).toBe(1)
    expect(result.current.errorMessage).toBeTruthy()
  })

  it('adopts the server\'s limit and key tier from the quota event', async () => {
    signedIn()
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/chat') {
        return new Response(
          'data: {"type":"text-delta","delta":"Hi!"}\n\n' +
            'data: {"type":"quota","remaining":19,"limit":20,"ownKey":true}\n\n' +
            'data: [DONE]\n\n',
          { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
        )
      }
      return Response.json({ quota: { limit: 3, remaining: 3, ownKey: false } })
    })

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.remainingQuota).toBe(3))

    await act(async () => {
      await result.current.handleSendMessage('Hello AURA!')
    })

    expect(result.current.remainingQuota).toBe(19)
    expect(result.current.quotaHasOwnKey).toBe(true)
  })

  it('remembers the server-reported guest limit across reloads', async () => {
    vi.mocked(useSession).mockReturnValue({ data: null, status: 'unauthenticated', update: vi.fn() })
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) => {
      if (String(input) === '/api/chat') {
        return new Response(
          'data: {"type":"text-delta","delta":"Hi!"}\n\n' +
            'data: {"type":"quota","remaining":4,"limit":5,"ownKey":false}\n\n' +
            'data: [DONE]\n\n',
          { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
        )
      }
      return Response.json({ token: 'mock-token' })
    })

    const first = renderHook(() => useAuraChat())
    await act(async () => {
      await first.result.current.handleSendMessage('Hello AURA!')
    })
    expect(first.result.current.remainingQuota).toBe(4)
    first.unmount()

    // A fresh mount (page reload) must not fall back to the hard-coded guess.
    const second = renderHook(() => useAuraChat())
    expect(second.result.current.remainingQuota).toBe(4)
  })
})

describe('Composer when the daily limit is reached', () => {
  const exhausted = (props: { quotaHasOwnKey?: boolean }) => {
    vi.mocked(useSession).mockReturnValue({
      data: {
        user: { email: 'student@dau.ac.in', role: 'student', erpId: '123' },
        expires: '9999-12-31T23:59:59.999Z',
      },
      status: 'authenticated',
      update: vi.fn(),
    })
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
    const link = screen.getByRole('link', { name: 'Add your own API key to ask more' })
    expect(link).toHaveAttribute('href', '/settings/api-keys')
  })

  it('does not offer a key to someone already on the higher tier', () => {
    exhausted({ quotaHasOwnKey: true })
    expect(screen.queryByRole('link', { name: /API key/ })).toBeNull()
    expect(screen.getByText(/resets at 5:30 AM IST/)).toBeInTheDocument()
  })
})
