import { chatStorageKeys, chatStorageScope } from "@/lib/auth/chat-storage"

export interface Command {
  id: string
  label: string
  group: "Go to" | "Chats" | "Actions"
  /** Other words someone may type for it. */
  words?: string
  href?: string
  action?: "theme" | "sign-out"
}

interface CommandUser {
  role?: string | null
  isAdmin?: boolean
  erpId?: string | null
  email?: string | null
}

const go = (label: string, href: string, words = ""): Command => ({ id: href, label, group: "Go to", href, words })

/** Every screen this person can open, as an address, plus their recent chats. */
export function commandsFor(user: CommandUser | null | undefined): Command[] {
  const role = user?.role ?? "guest"
  const student = role === "student"
  const faculty = role.startsWith("faculty") || role.startsWith("dean") || role === "registrar"
  const admin = role === "admin" || user?.isAdmin === true
  const adminPage = role === "admin" ? "/dashboard" : "/dashboard/admin"

  const screens: Command[] = [go("New chat", "/?chat=new", "ask question assistant")]
  if (student || faculty) screens.push(go("Booking assistant", "/book", "book appointment meeting professor cancel reschedule support help"))
  if (student) {
    screens.push(
      go("Campus Pulse", "/pulse", "reviews ratings feedback food canteen course professor"),
      go("Write a review", "/pulse/write", "campus pulse rate feedback anonymous"),
      go("Report a hostel problem", "/pulse/write?about=hostel", "campus pulse issue broken wifi water"),
      go("Timetable", "/dashboard", "dashboard classes schedule"),
      go("Study goals", "/dashboard?tab=goals", "dashboard automation plan"),
      go("Appointments and meetings", "/dashboard?tab=appointments", "dashboard bookings professor"),
      go("Campus events", "/dashboard?tab=events", "dashboard"),
    )
  } else if (faculty) {
    screens.push(
      go("Teaching schedule", "/dashboard", "dashboard timetable classes"),
      go("Appointment requests", "/dashboard?tab=appointments", "dashboard bookings students"),
      go("Office hours", "/dashboard?tab=availability", "dashboard availability"),
      go("Campus events", "/dashboard?tab=events", "dashboard"),
    )
  }
  if (admin) {
    screens.push(
      go("Admin: queries", adminPage, "dashboard telemetry traces questions"),
      go("Admin: access and roles", `${adminPage}?tab=access`, "dashboard bindings users permissions"),
      go("Admin: shared API keys", `${adminPage}?tab=keys`, "dashboard groq gemini"),
      go("Admin: features", `${adminPage}?tab=features`, "dashboard switches"),
      go("Admin: bug reports and errors", `${adminPage}?tab=bugs`, "dashboard"),
      go("Admin: speed", `${adminPage}?tab=latency`, "dashboard latency"),
    )
  }
  if (role !== "guest") {
    screens.push(go("Settings", "/settings", "preferences profile"))
    if (student || faculty) screens.push(go("Calendar settings", "/settings/calendar", "google sync scheduling"))
    screens.push(
      go("API keys and daily limit", "/settings/api-keys", "settings quota groq gemini"),
      go("Security", "/settings/security", "settings two-factor login password"),
      go("Privacy and sharing", "/settings/privacy", "settings data"),
    )
  } else {
    screens.push(go("Sign in", "/login", "login google"))
  }

  const actions: Command[] = [
    { id: "theme", label: "Switch between light and dark", group: "Actions", words: "theme mode colour color", action: "theme" },
  ]
  if (role !== "guest") actions.push({ id: "sign-out", label: "Sign out", group: "Actions", words: "log out logout", action: "sign-out" })
  return [...screens, ...recentChats(user), ...actions]
}

function recentChats(user: CommandUser | null | undefined): Command[] {
  try {
    const stored = JSON.parse(localStorage.getItem(chatStorageKeys(chatStorageScope(user)).threads) ?? "[]")
    if (!Array.isArray(stored)) return []
    return (stored as { id?: unknown; title?: unknown; updatedAt?: number }[])
      .filter((chat) => typeof chat.id === "string" && typeof chat.title === "string")
      .sort((a, b) => (b.updatedAt ?? 0) - (a.updatedAt ?? 0))
      .slice(0, 10)
      .map((chat) => ({
        id: `chat:${chat.id}`, label: String(chat.title), group: "Chats",
        href: `/?chat=${encodeURIComponent(String(chat.id))}`,
      }))
  } catch {
    return []
  }
}

/** Those that hold every typed word, the ones whose name starts with it first. */
export function matchCommands(commands: Command[], typed: string): Command[] {
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return commands
  const starts = (command: Command) => command.label.toLowerCase().startsWith(words.join(" "))
  return commands
    .filter((command) => {
      const text = `${command.label} ${command.words ?? ""}`.toLowerCase()
      return words.every((word) => text.includes(word))
    })
    .sort((a, b) => Number(starts(b)) - Number(starts(a)))
}
