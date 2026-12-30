export const answerProviders = ["groq", "gemini", "mixed", "cache", "local"] as const
export type AnswerProvider = (typeof answerProviders)[number]

export const providerLabels: Record<AnswerProvider, string> = {
  groq: "Groq",
  gemini: "Gemini",
  mixed: "Groq + Gemini",
  cache: "Cached",
  local: "Local",
}

export function isAnswerProvider(value: unknown): value is AnswerProvider {
  return answerProviders.some((provider) => value === provider)
}
