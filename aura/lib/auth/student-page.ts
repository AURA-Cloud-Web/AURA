import { getServerSession } from "next-auth"
import { redirect } from "next/navigation"
import { authOptions } from "@/lib/auth/options"

/** The signed-in student, or a redirect for everybody else. */
export async function requireStudent() {
  const user = (await getServerSession(authOptions))?.user
  if (!user) redirect("/login")
  if (user.role === "guest") redirect("/")
  if (user.role !== "student") redirect("/dashboard")
  return user
}
