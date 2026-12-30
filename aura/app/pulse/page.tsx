import { CampusPulse } from "@/components/features/pulse/CampusPulse"
import { requireStudent } from "@/lib/auth/student-page"

export const metadata = {
  title: "Campus Pulse · AURA",
  description: "What DAU students say about professors, courses, food and hostels.",
}

export default async function PulsePage() {
  const user = await requireStudent()
  return <CampusPulse isAdmin={user.isAdmin === true} />
}
