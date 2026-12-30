import { getServerSession } from "next-auth"
import { redirect } from "next/navigation"
import { BookingAssistant } from "@/components/features/booking-chat/BookingAssistant"
import { authOptions } from "@/lib/auth/options"
import { TOPICS } from "@/lib/booking-chat/script"

export const metadata = {
  title: "Booking Assistant · AURA",
  description: "Book, move or cancel meetings by chatting with AURA.",
}

export default async function BookPage({ searchParams }: { searchParams: Promise<{ topic?: string | string[] }> }) {
  const session = await getServerSession(authOptions)
  if (!session?.user) redirect("/login")

  const { role, erpId, isAdmin } = session.user
  if (role === "guest") redirect("/")
  // Admin accounts have no timetable or bookings of their own.
  if (role === "admin" || !erpId) redirect("/dashboard")

  const { topic } = await searchParams
  return (
    <BookingAssistant
      erpId={String(erpId)}
      isFaculty={role !== "student"}
      isAdmin={isAdmin === true}
      topic={TOPICS.find((one) => one === topic)}
    />
  )
}
