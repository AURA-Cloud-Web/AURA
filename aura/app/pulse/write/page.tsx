import { PulseWriter } from "@/components/features/pulse/PulseWriter"
import { requireStudent } from "@/lib/auth/student-page"
import { PULSE_TOPICS } from "@/lib/pulse-chat/script"

export const metadata = {
  title: "Share on Campus Pulse · AURA",
  description: "Write a review or report a hostel problem without your name.",
}

export default async function PulseWritePage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const user = await requireStudent()
  const { about, id } = await searchParams
  return (
    <PulseWriter
      about={PULSE_TOPICS.find((one) => one === about)}
      id={typeof id === "string" ? id.slice(0, 64) : undefined}
      isAdmin={user.isAdmin === true}
    />
  )
}
