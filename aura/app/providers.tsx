"use client"
import { useEffect } from "react"
import { usePathname, useRouter } from "next/navigation"
import { SessionProvider, useSession } from "next-auth/react"
import { KeyWelcome } from "@/components/features/settings/KeyWelcome"
import { CommandPaletteHost } from "@/components/features/CommandPaletteHost"

/**
 * A page that was already open when two-factor login was turned on elsewhere:
 * its session has lost its identity, so ask for the code instead of carrying on as a guest.
 */
function TwoFactorGate() {
  const pending = useSession().data?.user?.twoFactorPending === true
  const pathname = usePathname()
  const router = useRouter()
  useEffect(() => {
    if (pending && pathname !== "/two-factor") router.replace("/two-factor")
  }, [pending, pathname, router])
  return null
}

export default function Providers({ children }: { children: React.ReactNode }) {
  return (
    <SessionProvider>
      <TwoFactorGate />
      {children}
      <CommandPaletteHost />
      <KeyWelcome />
    </SessionProvider>
  )
}
