export type LlmProvider = "gemini" | "groq"

export interface LlmKeyStatus {
  set: boolean
  hint: string | null
  updatedAt: string | null
}

export interface LlmKeyEntry {
  id: string
  provider: LlmProvider
  label: string
  hint: string
  isActive: boolean
  isPrimary: boolean
  priority: number
  promptTokens: number
  completionTokens: number
  totalTokens: number
  requestCount: number
  todayTokens: number
  todayRequests: number
  dailyTokenLimit: number | null
  lastUsedAt: string | null
  lastError: string | null
  createdAt: string | null
  updatedAt: string | null
}

export interface LlmProviderUsageSummary {
  keyCount: number
  activeKeyCount: number
  todayTokens: number
  todayRequests: number
  totalTokens: number
  promptTokens: number
  completionTokens: number
  totalRequests: number
}

export interface LlmUsageSummary {
  todayTokens: number
  todayRequests: number
  totalTokens: number
  promptTokens: number
  completionTokens: number
  totalRequests: number
  activeKeyCount: number
  totalKeyCount: number
  byProvider: Record<LlmProvider, LlmProviderUsageSummary>
}

export interface LlmQuota {
  /** null means this role has no daily cap. */
  limit: number | null
  remaining: number | null
  ownKey: boolean
  limits: {
    noKey: number | null
    /** With one own key; each further key adds as much, up to a server-set ceiling. */
    ownKey: number | null
    /** What the limit becomes after adding one more key. */
    nextKey?: number | null
  }
}

/** Present only on the admin endpoint for the shared keys. */
export interface PlatformPoolInfo {
  /** Keys set in the server environment; used after the ones saved here. */
  serverKeys: Record<LlmProvider, number>
  /** Questions answered with the shared keys, across everyone, per UTC day. */
  dailyQuestions: { limit: number; remaining: number; perKey: number } | null
}

export interface LlmKeysState {
  keys: Record<LlmProvider, LlmKeyStatus>
  entries?: LlmKeyEntry[]
  usage?: LlmUsageSummary
  quota: LlmQuota | null
  platformFallback: boolean
  storageReady: boolean
  platform?: PlatformPoolInfo
}

export interface SaveKeyResponse extends LlmKeysState {
  verified?: boolean
  message?: string
  entryId?: string
}

export type LlmKeysResponse = SaveKeyResponse

export interface UpdateKeyEntryPatch {
  label?: string
  isActive?: boolean
  isPrimary?: boolean
  dailyTokenLimit?: number
  clearDailyLimit?: boolean
}
