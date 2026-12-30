"use client"

import { useId, useState, type FormEvent } from "react"
import { Loader2 } from "lucide-react"

import { inputClass } from "@/components/ui/fields"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"

/**
 * Asks for one code. `onSubmit` resolves to what went wrong, or null.
 * Remounts are cheap: give it a new `key` to start over.
 */
export function TwoFactorCodeForm({ action, onSubmit, recovery = true, autoFocus = false }: {
  action: string
  onSubmit: (code: string) => Promise<string | null>
  /** Offer recovery codes as well as the ones from the app. */
  recovery?: boolean
  autoFocus?: boolean
}) {
  const id = useId()
  const [useRecovery, setUseRecovery] = useState(false)
  const [code, setCode] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    const wanted = useRecovery ? 12 : 6
    if (code.replace(/[^a-z0-9]/gi, "").length !== wanted) {
      setError(useRecovery ? "A recovery code has 12 letters and numbers." : "Enter the 6 digits from your app.")
      return
    }
    setBusy(true)
    const problem = await onSubmit(code)
    setBusy(false)
    if (!problem) return
    setError(problem)
    setCode("")
  }

  return (
    <form noValidate onSubmit={(event) => void handleSubmit(event)} className="space-y-3">
      <div>
        <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-aura-navy">
          {useRecovery ? "Recovery code" : "Code from your authenticator app"}
        </label>
        <input
          key={String(useRecovery)}
          id={id}
          value={code}
          onChange={(event) => {
            setCode(event.target.value)
            setError(null)
          }}
          autoFocus={autoFocus || useRecovery}
          autoComplete={useRecovery ? "off" : "one-time-code"}
          inputMode={useRecovery ? "text" : "numeric"}
          autoCapitalize="characters"
          spellCheck={false}
          maxLength={useRecovery ? 20 : 7}
          placeholder={useRecovery ? "ABCD-EFGH-IJKL" : "123456"}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          className={cn(inputClass, "h-12 text-center font-mono text-lg tracking-[0.2em]")}
        />
        {error ? (
          <p id={`${id}-error`} role="alert" className="mt-1.5 text-xs font-medium text-destructive">{error}</p>
        ) : null}
      </div>
      <Button type="submit" disabled={busy} className="h-11 w-full">
        {busy ? <Loader2 className="size-4 animate-spin" /> : null}
        {action}
      </Button>
      {recovery ? (
        <button
          type="button"
          onClick={() => {
            setUseRecovery((on) => !on)
            setCode("")
            setError(null)
          }}
          className="min-h-9 w-full text-center text-sm font-medium text-aura-cobalt hover:underline"
        >
          {useRecovery ? "Use a code from your app" : "Can't open your app? Use a recovery code"}
        </button>
      ) : null}
    </form>
  )
}
