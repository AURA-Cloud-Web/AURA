import { describe, expect, it } from "vitest"
import { navAccess, navItems } from "@/lib/workspace-nav"

const bar = (user: Parameters<typeof navAccess>[0]) => navItems("/", navAccess(user)).map(({ short }) => short)

describe("workspace navigation", () => {
  it("offers each person only the places they can open", () => {
    expect(bar({ role: "student" })).toEqual(["Chat", "Dashboard", "Pulse", "Book", "Settings"])
    expect(bar({ role: "faculty" })).toEqual(["Chat", "Dashboard", "Book", "Settings"])
    expect(bar({ role: "dean_academic" })).toEqual(["Chat", "Dashboard", "Book", "Settings"])
    expect(bar({ role: "admin", isAdmin: true })).toEqual(["Chat", "Dashboard", "Settings"])
    expect(bar({ role: "student", isAdmin: true })).toEqual(["Chat", "Dashboard", "Pulse", "Book", "Admin", "Settings"])
  })

  it("marks one place as the current one", () => {
    const current = (path: string) => navItems(path, navAccess({ role: "student", isAdmin: true })).filter(({ active }) => active).map(({ short }) => short)
    expect(current("/")).toEqual(["Chat"])
    expect(current("/dashboard")).toEqual(["Dashboard"])
    expect(current("/dashboard/admin")).toEqual(["Admin"])
    expect(current("/settings/security")).toEqual(["Settings"])
  })
})
