import type { ChatMessage, ChatThread } from "@/lib/chat-types"

export const MAX_MESSAGES_PER_THREAD = 100

/** How many chats an account keeps, newest first. */
export const MAX_SAVED_THREADS = 10

export function prepareHistorySnapshot(threads: (ChatThread & { messages: ChatMessage[] })[]) {
  return threads.slice(0, MAX_SAVED_THREADS).map((thread) => {
    const omitted = Math.max(0, thread.messages.length - MAX_MESSAGES_PER_THREAD)
    return {
      ...thread,
      messages: thread.messages.slice(omitted).map(message => message.content.length <= 20_000
        ? message
        : { ...message, content: message.content.slice(0, 19_970).replace(/[\uD800-\uDBFF]$/, "") + "… [shortened for sync]" }),
      ...(omitted ? { summaryTurnCount: Math.max(0, (thread.summaryTurnCount ?? 0) - omitted) } : {}),
    }
  })
}

export function isFailedReply(content: string): boolean {
  return /^(sorry, i encountered an error|i'm having trouble (retrieving information|reaching the student records)|i'm experiencing a temporary connection|your question and the retrieved context together exceed|something went wrong while processing your request)/i.test(content.trim())
}

export function prepareBackendHistory(messages: ChatMessage[], question = ""): {
  history: Pick<ChatMessage, "role" | "content">[]
  sourceIndices: number[]
} {
  const groups: number[][] = []
  messages.forEach((message, index) => {
    if (message.role === "user" || !groups.length) groups.push([])
    groups[groups.length - 1].push(index)
  })
  const promptMessages = [...messages]
  const lastGroup = groups.at(-1)
  const lastIndex = lastGroup?.at(-1)
  const last = lastIndex === undefined ? undefined : messages[lastIndex]
  const confirmation = /^\s*(?:yes|yep|yeah|yup|sure|ok(?:ay)?|confirm(?:ed)?|proceed|go\s+ahead|go\s+for\s+it|do\s+it(?:\s+for\s+me)?|do\s+that|please(?:\s+do(?:\s+it(?:\s+for\s+me)?)?)?|please\s+proceed|sync\s+it)[\s.!]*$/i.test(question)
  const action = last?.calendar_action
  const calendarRemovalFollowup =
    /^\s*(?:please\s+)?(?:unsync|remove|delete|clear|wipe|undo)\s+(?:it|that|this|them|all\s+of\s+them)(?:\s+(?:from|off)\s+(?:my\s+)?(?:google\s+)?(?:calendars?|calenders?|celenders?|celendars?|calandars?|calanders?))?\s*[.!?]*\s*$/i.test(question)
  const calendarSyncReply =
    last?.role === "assistant" &&
    !last.content.startsWith("[Personal data") &&
    /\b(?:google\s+)?calendar\b.*\b(?:synced|added|connected)\b|\b(?:synced|connected)\b.*\b(?:google\s+)?calendar\b/i.test(last.content)
  const pendingAction = action?.type === "timetable_sync_confirmation" ? "sync_timetable"
    : action?.type === "confirmation_required" && action.provider === "google_calendar" &&
        (action.action === "sync_timetable" || action.action === "unsync_timetable") ? action.action
    : action?.type === "confirmation_required" && action.provider === "aura_timetable" &&
        action.action === "edit_timetable" ? action.action
    : calendarRemovalFollowup && calendarSyncReply ? "synced_timetable_context" : undefined
  // Only the latest live confirmation (or immediate post-sync removal request)
  // needs sanitized control context. Never send private preview/event details
  // or recover context from persisted placeholders.
  if (((confirmation && pendingAction !== "synced_timetable_context") || pendingAction === "synced_timetable_context") &&
      lastGroup?.length === 2 && last?.role === "assistant" &&
      pendingAction &&
      !lastGroup.some((index) => messages[index].is_error || isFailedReply(messages[index].content))) {
    promptMessages[lastGroup[0]] = { role: "user", content: pendingAction === "edit_timetable"
      ? messages[lastGroup[0]].content : "Manage my Google Calendar timetable." }
    promptMessages[lastIndex!] = { role: "assistant", content: pendingAction === "edit_timetable"
      ? "Confirm to apply the requested timetable change."
      : pendingAction === "unsync_timetable"
      ? "Confirm to remove AURA timetable events from Google Calendar."
      : pendingAction === "synced_timetable_context"
      ? "Done — your timetable is synced to Google Calendar."
      : "Confirm to sync your timetable to Google Calendar." }
  }
  const sourceIndices = groups
    .filter((group) => !group.some((index) => {
      const message = promptMessages[index]
      return message.is_error || message.is_personal_data ||
        message.content.startsWith("[Personal data") ||
        (message.role === "assistant" && isFailedReply(message.content))
    }))
    .flat()
    .filter((index) => promptMessages[index].content.trim())
  return {
    history: sourceIndices.map((index) => {
      const { role, content } = promptMessages[index]
      return { role, content }
    }),
    sourceIndices,
  }
}

export function foldedSourceCount(sourceIndices: number[], foldedTurns: number): number {
  if (!Number.isInteger(foldedTurns) || foldedTurns <= 0) return 0
  return (sourceIndices[Math.min(foldedTurns, sourceIndices.length) - 1] ?? -1) + 1
}
