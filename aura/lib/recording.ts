/** What the microphone may record, best first. Safari on many iPhones knows only MP4. */
export const RECORDING_TYPES = ["audio/webm", "audio/mp4", "audio/ogg", "audio/wav"] as const

/** A file name with an ending that /api/speech and the backend accept (ALLOWED_AUDIO in schemas.py). */
export function recordingName(mimeType: string): string {
  const subtype = /^(?:audio|video)\/(?:x-)?([a-z0-9]+)/i.exec(mimeType)?.[1]?.toLowerCase() ?? "webm"
  const ending: Record<string, string> = { mp4: "m4a", mpeg: "mp3", wave: "wav" }
  return `recording.${ending[subtype] ?? subtype}`
}
