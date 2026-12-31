/** A datetime-local field gives a local time without its zone. The server needs the instant. */
export function localTimeToInstant(value: string): string | null {
  return value ? new Date(value).toISOString() : null
}
