"use client"

import { useState, type FormEvent } from "react"
import { Loader2 } from "lucide-react"

import { SectionHeading, SurfaceCard } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { inputClass } from "@/components/ui/fields"
import { toastError, toastSuccess } from "@/lib/toast"
import { postTwoFactor } from "@/lib/two-factor-client"

/** For someone who lost their phone and their recovery codes. */
export function TwoFactorReset() {
  const [email, setEmail] = useState("")
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!asking) return setAsking(true)
    setBusy(true)
    const result = await postTwoFactor("/api/admin/users/two-factor/reset", { email })
    setBusy(false)
    setAsking(false)
    if (!result.ok) return toastError(result.error)
    toastSuccess(`${email.trim()} can sign in with Google alone again`)
    setEmail("")
  }

  return (
    <SurfaceCard>
      <SectionHeading title="Locked out of two-factor login"
        subtitle="Turns it off for someone who lost their phone and their recovery codes. Check first that it's really them. They get a notice, and it goes on the list of changes."
        className="mb-4" />
      <form onSubmit={(event) => void submit(event)} className="flex flex-col gap-2 sm:flex-row">
        <input type="email" required aria-label="Email of the person" placeholder="name@dau.ac.in" value={email}
          onChange={(event) => { setEmail(event.target.value); setAsking(false) }} className={`${inputClass} flex-1`} />
        <Button type="submit" variant={asking ? "destructive" : "outline"} disabled={busy}>
          {busy ? <Loader2 className="size-4 animate-spin" /> : null}
          {asking ? "Yes, turn it off" : "Turn it off"}
        </Button>
      </form>
    </SurfaceCard>
  )
}
