"use client"

import { useCallback } from "react"
import { GuidedChatPage } from "@/components/features/guided-chat/GuidedChatPage"
import type { Talk } from "@/hooks/use-guided-chat"
import { bookingScript, type Topic } from "@/lib/booking-chat/script"

interface BookingAssistantProps {
  erpId: string
  isFaculty: boolean
  isAdmin?: boolean
  /** Skips the first question. */
  topic?: Topic
}

export function BookingAssistant({ erpId, isFaculty, isAdmin = false, topic }: BookingAssistantProps) {
  const script = useCallback(
    (talk: Talk, again: boolean) => bookingScript(talk, { erpId, isFaculty }, again ? undefined : topic),
    [erpId, isFaculty, topic],
  )
  return (
    <GuidedChatPage
      title="Booking assistant"
      subtitle="Tap an option or type your answer. Nothing is saved until you say yes."
      activeHref="/book"
      script={script}
      showAdminLink={isAdmin}
      showPulse={!isFaculty}
    />
  )
}
