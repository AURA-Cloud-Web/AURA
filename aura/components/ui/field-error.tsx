import { AlertCircle } from "lucide-react"

/** The message under a field that needs fixing. Pair it with `useFieldErrors`. */
export function FieldError({ id, message }: { id: string; message?: string }) {
  if (!message) return null
  return (
    <p id={id} role="alert" className="mt-1 flex items-start gap-1 text-[11px] font-medium leading-snug text-destructive">
      <AlertCircle className="mt-px size-3 shrink-0" aria-hidden="true" />
      <span>{message}</span>
    </p>
  )
}
