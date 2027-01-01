import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { LlmKeysResponse } from '../lib/llm-keys-types'
import { jsonResponse } from './helpers/test-utils'

vi.mock('next-auth/react', () => ({
  useSession: vi.fn(() => ({ data: { user: { role: 'student' } }, status: 'authenticated' })),
}))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('next/link', () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>{children}</a>
  ),
}))

import ApiKeysSettingsPage from '../app/settings/api-keys/page'

const KEY = 'AIzaSy-fake-gemini-key-0123456789abcd'

const type = (el: HTMLElement, value: string) => fireEvent.change(el, { target: { value } })

function state(over: Partial<LlmKeysResponse> = {}): LlmKeysResponse {
  return {
    keys: {
      gemini: { set: false, hint: null, updatedAt: null },
      groq: { set: false, hint: null, updatedAt: null },
    },
    quota: { limit: 3, remaining: 2, ownKey: false, limits: { noKey: 3, ownKey: 20 } },
    platformFallback: true,
    storageReady: true,
    ...over,
  }
}

function mockServer(initial: LlmKeysResponse, onPut?: (provider: string, body: unknown) => Response) {
  global.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    if (method === 'GET') return jsonResponse(initial)
    const provider = url.split('/').pop() as string
    if (method === 'PUT') {
      if (onPut) return onPut(provider, JSON.parse(String(init?.body)))
      return jsonResponse(
        state({
          keys: {
            ...initial.keys,
            [provider]: { set: true, hint: KEY.slice(-4), updatedAt: '2026-10-05T00:00:00Z' },
          },
          quota: { limit: 20, remaining: 18, ownKey: true, limits: { noKey: 3, ownKey: 20 } },
          verified: true,
        }),
      )
    }
    return jsonResponse(state())
  }) as typeof fetch
}

describe('Settings > API keys page', () => {
  beforeEach(() => vi.clearAllMocks())

  it('shows today\'s allowance and what a key would change, from the server\'s numbers', async () => {
    mockServer(state())
    render(<ApiKeysSettingsPage />)
    expect(await screen.findByText('2 of 3 questions left today')).toBeInTheDocument()
    expect(screen.getByText(/we recommend adding both Gemini and Groq API keys/)).toBeInTheDocument()
    expect(screen.getByText(/key to ask 20 a day/)).toBeInTheDocument()
    expect(screen.getByText(/5:30 AM IST/i)).toBeInTheDocument()
  })

  it('keeps Save disabled until the key looks plausible, then sends it trimmed and clears the field', async () => {
    mockServer(state())
    render(<ApiKeysSettingsPage />)
    const geminiInput = await screen.findByLabelText('API key', { selector: '#key-gemini' })
    const save = within(screen.getByLabelText('API key', { selector: '#key-gemini' }).closest('section')!).getByRole('button', { name: 'Save key' })

    expect(save).toBeDisabled()
    type(geminiInput, 'short')
    expect(save).toBeDisabled()

    type(geminiInput, `  ${KEY}  `)
    expect(save).toBeEnabled()
    fireEvent.click(save)

    await waitFor(() => expect(screen.getByText("Key ending abcd")).toBeInTheDocument())
    const put = vi.mocked(global.fetch).mock.calls.find(([, init]) => init?.method === 'PUT')!
    expect(String(put[0])).toBe('/api/settings/llm-keys/gemini')
    expect(JSON.parse(String(put[1]?.body))).toEqual({ apiKey: KEY })
    expect(screen.getByText('Key saved. AURA will use it for your questions.')).toBeInTheDocument()
    expect(screen.getByText('18 of 20 questions left today')).toBeInTheDocument()
    expect((screen.getByLabelText('Add another key', { selector: '#key-gemini' }) as HTMLInputElement).value).toBe('')
  })

  it('says what another key adds, and stops at the ceiling', async () => {
    const quota = { limit: 40, remaining: 31, ownKey: true, limits: { noKey: 3, ownKey: 20, nextKey: 60 } }
    mockServer(state({ quota }))
    const { unmount } = render(<ApiKeysSettingsPage />)
    expect(await screen.findByText(/Add another key to ask 60 a day/)).toBeInTheDocument()
    unmount()
    mockServer(state({ quota: { ...quota, limit: 100, limits: { ...quota.limits, nextKey: 100 } } }))
    render(<ApiKeysSettingsPage />)
    expect(await screen.findByText('31 of 100 questions left today')).toBeInTheDocument()
    expect(screen.queryByText(/key to ask \d/)).toBeNull()
  })

  it.each([
    ['Gemini', 'Google AI Studio', 'https://aistudio.google.com/apikey', 'free-tier project', 'gemini'],
    ['Groq', 'Groq Console', 'https://console.groq.com/keys', 'Free plan', 'groq'],
  ])('keeps the %s guide next to its matching key field', async (name, link, url, tier, id) => {
    mockServer(state())
    render(<ApiKeysSettingsPage />)
    const summary = await screen.findByText(`How to get a free ${name} API key`)
    fireEvent.click(summary)
    const guide = summary.closest('details')!
    expect(guide.open).toBe(true)
    expect(within(guide).getByRole('link', { name: link })).toHaveAttribute('href', url)
    expect(guide).toHaveTextContent(tier)
    expect(guide).toHaveTextContent('Save key')
    expect(guide).toHaveTextContent('never paste it in chat')
    expect(guide.closest('section')!.querySelector('input[type=password]')).toHaveAttribute('id', `key-${id}`)
  })

  it('stops recommending setup after both providers have a key', async () => {
    const saved = { set: true, hint: 'abcd', updatedAt: null }
    mockServer(state({ keys: { groq: saved, gemini: saved } }))
    render(<ApiKeysSettingsPage />)
    await screen.findByText('2 of 3 questions left today')
    expect(screen.queryByText(/we recommend adding both Gemini and Groq API keys/)).toBeNull()
  })

  it('treats the key field as a secret', async () => {
    mockServer(state())
    render(<ApiKeysSettingsPage />)
    const input = await screen.findByLabelText('API key', { selector: '#key-groq' })
    expect(input).toHaveAttribute('type', 'password')
    expect(input).toHaveAttribute('autocomplete', 'off')
  })

  it('shows the server\'s reason when a key is rejected and keeps what was typed', async () => {
    mockServer(state(), () => jsonResponse({ error: 'The provider rejected this key.' }, 422))
    render(<ApiKeysSettingsPage />)
    const input = await screen.findByLabelText('API key', { selector: '#key-gemini' })
    type(input, KEY)
    fireEvent.click(within(screen.getByLabelText('API key', { selector: '#key-gemini' }).closest('section')!).getByRole('button', { name: 'Save key' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('The provider rejected this key.')
    expect((input as HTMLInputElement).value).toBe(KEY)
  })

  it('explains when a key was saved but could not be verified', async () => {
    mockServer(state(), () =>
      jsonResponse(
        state({
          keys: {
            gemini: { set: true, hint: 'abcd', updatedAt: null },
            groq: { set: false, hint: null, updatedAt: null },
          },
          verified: false,
        }),
      ),
    )
    render(<ApiKeysSettingsPage />)
    type(await screen.findByLabelText('API key', { selector: '#key-gemini' }), KEY)
    fireEvent.click(within(screen.getByLabelText('API key', { selector: '#key-gemini' }).closest('section')!).getByRole('button', { name: 'Save key' }))
    expect(await screen.findByText(/could not be reached to check it/)).toBeInTheDocument()
  })

  it('removes a saved key', async () => {
    mockServer(
      state({
        keys: {
          gemini: { set: true, hint: 'wxyz', updatedAt: null },
          groq: { set: false, hint: null, updatedAt: null },
        },
        quota: { limit: 20, remaining: 20, ownKey: true, limits: { noKey: 3, ownKey: 20 } },
      }),
    )
    render(<ApiKeysSettingsPage />)
    expect(await screen.findByText("Key ending wxyz")).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Remove/ }))
    expect(await screen.findByText('Key removed.')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText("Key ending wxyz")).toBeNull())
  })

  it('adds a second key on Enter instead of overwriting the first', async () => {
    mockServer(
      state({
        keys: {
          groq: { set: true, hint: 'wxyz', updatedAt: null },
          gemini: { set: false, hint: null, updatedAt: null },
        },
      }),
    )
    render(<ApiKeysSettingsPage />)
    const input = await screen.findByLabelText('Add another key', { selector: '#key-groq' })
    type(input, KEY)
    fireEvent.submit(input.closest('form')!)
    await waitFor(() =>
      expect(vi.mocked(global.fetch).mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true),
    )
    expect(vi.mocked(global.fetch).mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(false)
  })

  it('disables saving and says why when the server cannot store keys', async () => {
    mockServer(state({ storageReady: false }))
    render(<ApiKeysSettingsPage />)
    expect(await screen.findByText(/not enabled on this server yet/)).toBeInTheDocument()
    expect(screen.getByLabelText('API key', { selector: '#key-gemini' })).toBeDisabled()
  })

  it('says no limit applies for an exempted role', async () => {
    mockServer(state({ quota: { limit: null, remaining: null, ownKey: false, limits: { noKey: null, ownKey: null } } }))
    render(<ApiKeysSettingsPage />)
    expect(await screen.findByText("No daily limit")).toBeInTheDocument()
  })

  it('shows an error state when the settings cannot be loaded', async () => {
    global.fetch = vi.fn(async () => jsonResponse({ error: 'Backend unavailable' }, 502)) as typeof fetch
    render(<ApiKeysSettingsPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Backend unavailable')
  })
})
