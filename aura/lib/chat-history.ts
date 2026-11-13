import type { ChatMessage } from "@/lib/chat-types"

export function isFailedReply(content: string): boolean {
  return /^(sorry, i encountered an error|i'm having trouble (retrieving information|reaching the student records)|i'm experiencing a temporary connection|your question and the retrieved context together exceed|something went wrong while processing your request)/i.test(content.trim())
}

export function prepareBackendHistory(messages: ChatMessage[]): {
  history: Pick<ChatMessage, "role" | "content">[]
  sourceIndices: number[]
} {
  const groups: number[][] = []
  messages.forEach((message, index) => {
    if (message.role === "user" || !groups.length) groups.push([])
    groups[groups.length - 1].push(index)
  })
  const sourceIndices = groups
    .filter((group) => !group.some((index) => {
      const message = messages[index]
      return message.is_error || message.is_personal_data ||
        message.content.startsWith("[Personal data") ||
        (message.role === "assistant" && isFailedReply(message.content))
    }))
    .flat()
    .filter((index) => messages[index].content.trim())
  return {
    history: sourceIndices.map((index) => {
      const { role, content } = messages[index]
      return { role, content }
    }),
    sourceIndices,
  }
}

export function foldedSourceCount(sourceIndices: number[], foldedTurns: number): number {
  if (!Number.isInteger(foldedTurns) || foldedTurns <= 0) return 0
  return (sourceIndices[Math.min(foldedTurns, sourceIndices.length) - 1] ?? -1) + 1
}
