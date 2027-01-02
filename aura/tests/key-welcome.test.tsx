import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { KeyWelcome } from '@/components/features/settings/KeyWelcome'
import { jsonResponse } from './helpers/test-utils'

const session = vi.hoisted(() => vi.fn())
const pathname = vi.hoisted(() => vi.fn())
vi.mock('next-auth/react', () => ({ useSession: session }))
vi.mock('next/navigation', () => ({ usePathname: pathname }))
vi.mock('next/link', () => ({
  default: ({ href, children, onClick }: React.ComponentProps<'a'>) => (
    <a href={href} onClick={(event) => { event.preventDefault(); onClick?.(event) }}>{children}</a>
  ),
}))

function login(over = {}) {
  session.mockReturnValue({ status: 'authenticated', data: { user: {
    role: 'student', erpId: 'S1', newRegistration: true, ...over,
  } } })
}

function mockKeys(over = {}) {
  vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({
    storageReady: true,
    keys: { groq: { set: false }, gemini: { set: false } },
    quota: { limit: 4, ownKey: false, limits: { ownKey: 25 } },
    ...over,
  })))
}

beforeEach(() => {
  localStorage.clear()
  login()
  mockKeys()
  pathname.mockReturnValue('/')
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('shows the server limits and links to the guide once per new account', async () => {
  const view = render(<KeyWelcome />)
  expect(await screen.findByRole('dialog')).toHaveTextContent('4 to 25 questions')
  expect(screen.getByRole('dialog')).toHaveTextContent('we recommend adding both Gemini and Groq API keys')
  expect(screen.getByRole('dialog')).toHaveTextContent('Download AURA as an app')
  const link = screen.getByRole('link', { name: 'Add API keys' })
  expect(link).toHaveAttribute('href', '/settings/api-keys')
  fireEvent.click(link)
  view.unmount()
  const second = render(<KeyWelcome />)
  expect(fetch).toHaveBeenCalledTimes(1)
  login({ erpId: 'F2', role: 'faculty' })
  second.rerender(<KeyWelcome />)
  fireEvent.click(await screen.findByRole('button', { name: 'Dismiss key setup' }))
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('only reminds on a later visit after a day, even on a subsequent login', async () => {
  const start = Date.now()
  const now = vi.spyOn(Date, 'now').mockReturnValue(start)
  const view = render(<KeyWelcome />)
  fireEvent.click(await screen.findByText('Remind me later'))
  view.unmount()
  login({ newRegistration: false })
  render(<KeyWelcome />).unmount()
  expect(fetch).toHaveBeenCalledTimes(1)
  now.mockReturnValue(start + 86_400_001)
  render(<KeyWelcome />)
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
})

it.each([{ role: 'guest' }, { role: 'admin' }, { newRegistration: false }, { twoFactorPending: true }])(
  'does not load key settings for an ineligible account %o', (user) => {
    login(user)
    render(<KeyWelcome />)
    expect(fetch).not.toHaveBeenCalled()
  },
)

it('leaves the API key page unobstructed', () => {
  pathname.mockReturnValue('/settings/api-keys')
  render(<KeyWelcome />)
  expect(fetch).not.toHaveBeenCalled()
})

it.each([{ storageReady: false }, { entries: [{ id: 'key1' }] }, { quota: null },
  { quota: { limit: null, limits: { ownKey: null } } },
])('skips an unavailable or unnecessary offer %o', async (data) => {
  mockKeys(data)
  render(<KeyWelcome />)
  await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
  await new Promise(resolve => setTimeout(resolve, 0))
  expect(screen.queryByRole('dialog')).toBeNull()
})
