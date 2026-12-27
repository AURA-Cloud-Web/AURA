"use client"

import { useCallback, useId, useState, type FormEvent } from "react"
import { flushSync } from "react-dom"

type Errors<Name extends string> = Partial<Record<Name, string>>

/**
 * Error messages that belong to one field of a form.
 *
 * Spread `field(name)` on the control and render `<FieldError {...error(name)} />`
 * under it: the two are linked for screen readers, and a message goes away as
 * soon as its field is edited (give the form `onChange={clearEdited}`).
 */
export function useFieldErrors<Name extends string>() {
  const prefix = useId()
  const [errors, setErrors] = useState<Errors<Name>>({})

  /** Shows these messages, and moves to the first field that has one. Returns true when there are none. */
  const show = useCallback((next: Errors<Name>): boolean => {
    // Written to the page first, so focus lands on a field that already has its message.
    flushSync(() => setErrors(next))
    const first = Object.keys(next).find((name) => next[name as Name])
    if (first) document.getElementById(`${prefix}-${first}`)?.focus()
    return !first
  }, [prefix])

  const clear = useCallback((name: Name) => {
    setErrors((current) => (current[name] ? { ...current, [name]: undefined } : current))
  }, [])

  const clearEdited = useCallback((event: FormEvent<HTMLElement>) => {
    const { name } = event.target as HTMLInputElement
    if (name) clear(name as Name)
  }, [clear])

  const field = (name: Name) => ({
    id: `${prefix}-${name}`,
    name,
    "aria-invalid": errors[name] ? (true as const) : undefined,
    "aria-describedby": errors[name] ? `${prefix}-${name}-error` : undefined,
  })

  /** Like `field`, for a button that stands for the choice: buttons can't be marked invalid. */
  const choice = (name: Name) => ({
    id: `${prefix}-${name}`,
    "aria-describedby": errors[name] ? `${prefix}-${name}-error` : undefined,
  })

  const error = (name: Name) => ({ id: `${prefix}-${name}-error`, message: errors[name] })

  return { show, clear, clearEdited, field, choice, error }
}
