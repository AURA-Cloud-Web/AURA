import { Analytics } from '@vercel/analytics/next'
import type { Metadata, Viewport } from 'next'
import { Geist, Geist_Mono } from 'next/font/google'
import { Toaster } from 'sonner'
import { Tooltips } from "@/components/ui/tooltips"
import Providers from './providers'
import './globals.css'

const geistSans = Geist({ variable: '--font-geist-sans', subsets: ['latin'] })
const geistMono = Geist_Mono({
  variable: '--font-geist-mono',
  subsets: ['latin'],
})

export const metadata: Metadata = {
  title: 'AURA · DAU Assistant',
  description:
    'AURA is the AI assistant for Dhirubhai Ambani University — ask about programs, admissions, and campus life.',
  manifest: '/manifest.json',
  icons: {
    icon: [
      {
        url: '/icon-light-32x32.png?v=fold',
        sizes: '32x32',
        media: '(prefers-color-scheme: light)',
      },
      {
        url: '/icon-dark-32x32.png?v=fold',
        sizes: '32x32',
        media: '(prefers-color-scheme: dark)',
      },
      {
        url: '/icon.svg?v=fold',
        sizes: 'any',
        type: 'image/svg+xml',
      },
    ],
    apple: { url: '/apple-icon.png?v=fold', sizes: '180x180' },
  },
}

export const viewport: Viewport = {
  colorScheme: 'light dark',
}

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode
}>) {
  return (
    <html lang="en" suppressHydrationWarning className={`${geistSans.variable} ${geistMono.variable}`}>
      <head>
        {/* Apply the stored choice before paint, including full-page sign-in redirects. */}
        <script dangerouslySetInnerHTML={{ __html: `
          (() => {
            const system = matchMedia('(prefers-color-scheme: dark)')
            function sync() {
              let mode
              try { mode = localStorage.getItem('aura-theme') } catch {}
              document.documentElement.classList.toggle('dark',
                mode === 'dark' || (mode !== 'light' && system.matches))
            }
            sync()
            system.addEventListener('change', sync)
            window.addEventListener('storage', e => {
              if (e.key === 'aura-theme' || e.key === null) sync()
            })
          })()
        ` }} />
      </head>
      <body className="font-sans antialiased">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[100] focus:rounded-lg focus:bg-primary focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-primary-foreground focus:shadow-lg"
        >
          Skip to main content
        </a>
        <Providers>
          {children}
          <Tooltips />
          <Toaster
            position="top-center"
            toastOptions={{
              style: {
                background: 'var(--popover)',
                border: '1px solid var(--border)',
                color: 'var(--popover-foreground)',
                boxShadow: '0 10px 28px -12px rgba(11, 27, 59, 0.16)',
              },
            }}
          />
          {process.env.VERCEL === '1' &&
            process.env.NEXT_PUBLIC_VERCEL_ANALYTICS === '1' && <Analytics />}
        </Providers>
      </body>
    </html>
  )
}
