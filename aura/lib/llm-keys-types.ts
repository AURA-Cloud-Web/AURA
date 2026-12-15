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
    ownKey: number | null
  }
}

export interface LlmKeysState {
  keys: Record<LlmProvider, LlmKeyStatus>
  entries?: LlmKeyEntry[]
  usage?: LlmUsageSummary
  quota: LlmQuota | null
  platformFallback: boolean
  storageReady: boolean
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
