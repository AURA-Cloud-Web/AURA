import { act, renderHook } from '@testing-library/react'
import { useSession } from 'next-auth/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  parseRetryAfterSeconds,
  readShedSignal,
  shedErrorFor,
  useAuraChat,
} from '../hooks/use-aura-chat'
import { jsonResponse, mockSessionValue } from './helpers/test-utils'

vi.mock('next-auth/react', () => ({ useSession: vi.fn() }))

function shedResponse(status: number, body: Record<string, unknown>, headers: Record<string, string>): Response {
  return jsonResponse(body, status, headers)
}

describe('readShedSignal — capacity shed vs question quota', () => {
  it('recognises an edge 429 overload', async () => {
    const signal = await readShedSignal(
      shedResponse(
        429,
        { detail: 'busy', code: 'EDGE_OVERLOADED', shedBy: 'edge', retryAfter: 5 },
        { 'Retry-After': '5', 'X-Aura-Shed-By': 'edge' },
      ),
    )
    expect(signal).toEqual({ shedBy: 'edge', retryAfterSeconds: 5 })
  })

  it('recognises a backend admission 503 where Retry-After header wins', async () => {
    const signal = await readShedSignal(
      shedResponse(
        503,
        { code: 'ADMISSION_OVERLOADED', shedBy: 'backend', retryAfter: 5 },
        { 'Retry-After': '7', 'X-Aura-Shed-By': 'backend' },
      ),
    )
    expect(signal).toEqual({ shedBy: 'backend', retryAfterSeconds: 7 })
  })

  it('returns null for a real quota 429 so the quota branch still runs', async () => {
    expect(await readShedSignal(new Response('Question limit reached', { status: 429 }))).toBeNull()
  })

  it('returns null for a BFF quota 429 carrying RATE_LIMITED', async () => {
    expect(await readShedSignal(shedResponse(429, { error: 'Question limit reached', code: 'RATE_LIMITED' }, {}))).toBeNull()
  })

  it('falls back to the header alone when the body is not JSON', async () => {
    const signal = await readShedSignal(
      new Response('<html>429</html>', {
        status: 429,
        headers: { 'Retry-After': '5', 'X-Aura-Shed-By': 'edge' },
      }),
    )
    expect(signal).toEqual({ shedBy: 'edge', retryAfterSeconds: 5 })
  })

  it('ignores statuses that are not a shed', async () => {
    expect(await readShedSignal(new Response('', { status: 500 }))).toBeNull()
  })
})

describe('parseRetryAfterSeconds', () => {
  it('reads delta-seconds and HTTP-dates', () => {
    expect(parseRetryAfterSeconds('5')).toBe(5)
    expect(parseRetryAfterSeconds(new Date(Date.now() + 12_000).toUTCString())).toBeGreaterThan(0)
  })

  it.each([
    [null, undefined, 5],
    ['soon', undefined, 5],
    ['-3', undefined, 5],
    [null, 9, 9],
  ])('falls back when missing or invalid (%s, %s -> %i)', (header, fallback, expected) => {
    expect(parseRetryAfterSeconds(header, fallback)).toBe(expected)
  })
})

describe('shedErrorFor', () => {
  it.each([
    ['edge', 5, "Lots of students are using AURA right now ☀️ Please try again in about a minute. This question wasn't counted."],
    ['backend', 90, "Lots of students are using AURA right now ☀️ Please try again in about 2 minutes. This question wasn't counted."],
  ] as const)('produces a retryable, user-safe message for %s (%is)', (shedBy, retryAfterSeconds, expected) => {
    expect(shedErrorFor({ shedBy, retryAfterSeconds }).message).toBe(expected)
  })
})

describe('useAuraChat overload handling', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true, advanceTimeDelta: 500 })
    vi.clearAllMocks()
    localStorage.clear()
    global.fetch = vi.fn()
    mockSessionValue(useSession, null)
  })

  afterEach(() => vi.useRealTimers())

  const chatCalls = () => vi.mocked(global.fetch).mock.calls.filter(([url]) => String(url) === '/api/chat').length
  const full = () => shedResponse(503, { code: 'ADMISSION_OVERLOADED' }, { 'Retry-After': '5', 'X-Aura-Shed-By': 'backend' })

  it('keeps the question in the queue and answers once a slot is free', async () => {
    let attempts = 0
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) => {
      if (String(input) !== '/api/chat') return jsonResponse({ token: 'mock-token' })
      attempts += 1
      return attempts < 3
        ? full()
        : new Response('data: {"type":"text-delta","delta":"The library opens at 8."}\n\ndata: [DONE]\n\n',
            { headers: { 'Content-Type': 'text/event-stream' } })
    })

    const { result } = renderHook(() => useAuraChat())
    let sending: Promise<unknown> = Promise.resolve()
    await act(async () => {
      sending = Promise.resolve(result.current.handleSendMessage('When does the library open?'))
      await vi.advanceTimersByTimeAsync(100)
    })
    expect(result.current.thinkingStep).toContain('in the queue')
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000)
      await sending
    })

    expect(attempts).toBe(3)
    expect(result.current.errorMessage).toBeNull()
    expect(result.current.messages.map((message) => message.content)).toEqual([
      'When does the library open?', 'The library opens at 8.',
    ])
  })

  it('stops after a few tries instead of queueing forever', async () => {
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat' ? full() : jsonResponse({ token: 'mock-token' }))

    const { result } = renderHook(() => useAuraChat())
    await act(async () => {
      const sending = result.current.handleSendMessage('Hello AURA!')
      await vi.advanceTimersByTimeAsync(60_000)
      await sending
    })
    expect(chatCalls()).toBe(4)
    expect(result.current.loading).toBe(false)
  })

  it('leaves a long wait to the user', async () => {
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat'
        ? shedResponse(429, { code: 'IP_RATE_LIMITED' }, { 'Retry-After': '60', 'X-Aura-Shed-By': 'backend' })
        : jsonResponse({ token: 'mock-token' }))

    const { result } = renderHook(() => useAuraChat())
    await act(async () => {
      await result.current.handleSendMessage('Hello AURA!')
    })
    expect(chatCalls()).toBe(1)
    expect(result.current.errorMessage).toContain('about a minute')
  })

  it.each([
    ['edge 429 overload', 429, { error: 'busy', code: 'EDGE_OVERLOADED', shedBy: 'edge', retryAfter: 5 }, { 'Retry-After': '5', 'X-Aura-Shed-By': 'edge' }],
    ['backend admission 503', 503, { error: 'peak load', code: 'ADMISSION_OVERLOADED', shedBy: 'backend', retryAfter: 5 }, { 'Retry-After': '5', 'X-Aura-Shed-By': 'backend' }],
  ])("does not burn a guest's quota on %s", async (_label, status, body, headers) => {
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat' ? shedResponse(status, body, headers) : jsonResponse({ token: 'mock-token' }),
    )

    const { result } = renderHook(() => useAuraChat())
    expect(result.current.remainingQuota).toBe(3)

    await act(async () => {
      const sending = result.current.handleSendMessage('Hello AURA!')
      await vi.advanceTimersByTimeAsync(60_000)
      await sending
    })

    expect(result.current.remainingQuota).toBe(3)
    expect(result.current.errorMessage).toContain('Lots of students are using AURA')
  })

  it('still pins a guest to 0 on a genuine quota 429', async () => {
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/chat'
        ? jsonResponse({ error: 'Question limit reached', code: 'RATE_LIMITED' }, 429)
        : jsonResponse({ token: 'mock-token' }),
    )

    const { result } = renderHook(() => useAuraChat())
    await act(async () => {
      await result.current.handleSendMessage('Hello AURA!')
    })

    expect(result.current.remainingQuota).toBe(0)
    expect(result.current.errorMessage).toContain('Question limit reached')
  })
})
