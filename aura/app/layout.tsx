import { Analytics } from '@vercel/analytics/next'
import type { Metadata, Viewport } from 'next'
import { Geist, Geist_Mono } from 'next/font/google'
import { Toaster } from 'sonner'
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
  generator: 'v0.app',
  manifest: '/manifest.json',
  icons: {
    icon: [
      {
        url: '/icon-light-32x32.png',
        media: '(prefers-color-scheme: light)',
      },
      {
        url: '/icon-dark-32x32.png',
        media: '(prefers-color-scheme: dark)',
      },
      {
        url: '/icon.svg',
        type: 'image/svg+xml',
      },
    ],
    apple: '/apple-icon.png',
  },
}

export const viewport: Viewport = {
  colorScheme: 'light',
  themeColor: '#ffffff',
}

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode
}>) {
  return (
    <html lang="en" className={`${geistSans.variable} ${geistMono.variable} bg-[#f5f8ff]`}>
      <body className="font-sans antialiased bg-[#f5f8ff] text-[#0b1b3b]">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[100] focus:rounded-lg focus:bg-[#2563eb] focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-white focus:shadow-lg"
        >
          Skip to main content
        </a>
        <Providers>
          {children}
          <Toaster
            theme="light"
            position="top-center"
            toastOptions={{
              style: {
                background: '#ffffff',
                border: '1px solid #dce6f7',
                color: '#0b1b3b',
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
