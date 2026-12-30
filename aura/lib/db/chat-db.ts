import type { ChatMessage, ChatThread } from "@/lib/chat-types"
import { backendUrl } from "@/lib/api/backend"
import { signInternalJwt, type InternalJwtPayload } from "@/lib/auth/internal-jwt"

export interface StoredThread extends ChatThread {
  messages: ChatMessage[]
}

export class HistoryStoreError extends Error {
  constructor(public readonly status: number) {
    super("Chat history is temporarily unavailable")
  }
}

/** What the server holds, and which chats a device has to drop because another one deleted them. */
export interface HistoryState {
  threads: StoredThread[]
  deletedIds?: string[]
  /** Every chat last used up to this moment is deleted. */
  clearedAt?: number
}

export interface HistoryDeletions {
  deletedIds?: string[]
  restoredIds?: string[]
  clearedAt?: number
}

async function historyRequest(identity: InternalJwtPayload, method: "GET" | "POST" | "PATCH", body?: object) {
  const response = await fetch(backendUrl("/history"), {
    method,
    headers: {
      Authorization: `Bearer ${signInternalJwt(identity)}`,
      "Content-Type": "application/json",
    },
    ...(body ? { body: JSON.stringify(body) } : {}),
    cache: "no-store",
    signal: AbortSignal.timeout(15_000),
  })
  if (response.status !== 409 && !response.ok) throw new HistoryStoreError(response.status)
  return response
}

export async function getHistoryForUser(identity: InternalJwtPayload): Promise<HistoryState> {
  const response = await historyRequest(identity, "GET")
  if (!response.ok) throw new HistoryStoreError(response.status)
  return await response.json() as HistoryState
}

export async function changeDeletedForUser(identity: InternalJwtPayload, change: HistoryDeletions): Promise<void> {
  const response = await historyRequest(identity, "PATCH", change)
  if (!response.ok) throw new HistoryStoreError(response.status)
}

export async function saveThreadsForUser(
  identity: InternalJwtPayload,
  threads: StoredThread[],
  clientSyncAt?: number,
): Promise<{ ok: true } | { ok: false; reason: "stale" }> {
  const response = await historyRequest(identity, "POST", { threads, clientSyncAt })
  return response.status === 409 ? { ok: false, reason: "stale" } : { ok: true }
}
