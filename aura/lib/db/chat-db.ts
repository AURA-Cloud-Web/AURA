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

async function historyRequest(identity: InternalJwtPayload, threads?: StoredThread[], clientSyncAt?: number) {
  const response = await fetch(backendUrl("/history"), {
    method: threads === undefined ? "GET" : "POST",
    headers: {
      Authorization: `Bearer ${signInternalJwt(identity)}`,
      "Content-Type": "application/json",
    },
    ...(threads === undefined ? {} : { body: JSON.stringify({ threads, clientSyncAt }) }),
    cache: "no-store",
    signal: AbortSignal.timeout(15_000),
  })
  if (response.status !== 409 && !response.ok) throw new HistoryStoreError(response.status)
  return response
}

export async function getThreadsForUser(identity: InternalJwtPayload): Promise<StoredThread[]> {
  const response = await historyRequest(identity)
  if (!response.ok) throw new HistoryStoreError(response.status)
  const data = await response.json() as { threads: StoredThread[] }
  return data.threads
}

export async function saveThreadsForUser(
  identity: InternalJwtPayload,
  threads: StoredThread[],
  clientSyncAt?: number,
): Promise<{ ok: true } | { ok: false; reason: "stale" }> {
  const response = await historyRequest(identity, threads, clientSyncAt)
  return response.status === 409 ? { ok: false, reason: "stale" } : { ok: true }
}
