"use client"

import { useCallback } from "react"
import { GuidedChatPage } from "@/components/features/guided-chat/GuidedChatPage"
import type { Talk } from "@/hooks/use-guided-chat"
import type { PulseCategory } from "@/lib/pulse"
import { pulseScript } from "@/lib/pulse-chat/script"

export function PulseWriter({ about, id, isAdmin = false }: { about?: PulseCategory; id?: string; isAdmin?: boolean }) {
  const script = useCallback((talk: Talk, again: boolean) => pulseScript(talk, again ? {} : { about, id }), [about, id])
  return (
    <GuidedChatPage
      title="Share on Campus Pulse"
      subtitle="Tap an option or type your answer. Nothing is posted until you say yes."
      activeHref="/pulse"
      script={script}
      showAdminLink={isAdmin}
      showPulse
    />
  )
}
