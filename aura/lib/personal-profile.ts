import { apiFetch } from "@/lib/auth-client"
import type { StudentProfile } from "@/lib/chat-types"

async function answer(response: Response): Promise<StudentProfile | null> {
  if (!response.ok) throw new Error("Profile unavailable")
  const { profile } = (await response.json()) as { profile?: Partial<StudentProfile> | null }
  if (!profile) return null
  return { name: profile.name ?? "", program: profile.program ?? "", year: profile.year ?? "", interests: profile.interests ?? "" }
}

/** The profile saved on the account, or null if none was saved yet. */
export async function readProfile(): Promise<StudentProfile | null> {
  return answer(await apiFetch("/api/profile/personal", { cache: "no-store" }))
}

/** Saves it for all of the person's devices. `onlyFirst` keeps an earlier one. Returns what is stored. */
export async function writeProfile(profile: StudentProfile, onlyFirst = false): Promise<StudentProfile | null> {
  return answer(await apiFetch("/api/profile/personal", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ profile, onlyFirst }),
  }))
}
