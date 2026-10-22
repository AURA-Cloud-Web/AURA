export type LlmProvider = "gemini" | "groq"

export interface LlmKeyStatus {
  set: boolean
  /** Last four characters of the saved key, for display only. */
  hint: string | null
  updatedAt: string | null
}

/** Today's question allowance as computed by the server (the one chat enforces). */
export interface LlmQuota {
  /** null = unlimited (role exempted by the server config). */
  limit: number | null
  remaining: number | null
  ownKey: boolean
  limits: { noKey: number | null; ownKey: number | null }
}

export interface LlmKeysResponse {
  keys: Record<LlmProvider, LlmKeyStatus>
  quota: LlmQuota | null
  /** Whether chat works for people who have not saved a key of their own. */
  platformFallback: boolean
  /** False when the server has no vault key, so keys cannot be stored. */
  storageReady: boolean
  /** Set by PUT: false when the provider could not be reached to verify the key. */
  verified?: boolean
}
