import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { signOut, useSession } from "next-auth/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { CommandPalette } from "@/components/features/CommandPalette"
import { CommandPaletteHost } from "@/components/features/CommandPaletteHost"
import { useUrlTab } from "@/hooks/use-url-tab"
import { commandsFor, matchCommands } from "@/lib/commands"

const nav = vi.hoisted(() => ({ push: vi.fn(), pathname: "/dashboard", search: "" }))
vi.mock("next-auth/react", () => ({ useSession: vi.fn(), signOut: vi.fn() }))
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push }),
  usePathname: () => nav.pathname,
  useSearchParams: () => new URLSearchParams(nav.search),
}))

const student = { role: "student", erpId: "202401001" }

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  Object.assign(nav, { pathname: "/dashboard", search: "" })
  vi.mocked(useSession).mockReturnValue({ data: { user: student }, status: "authenticated" } as never)
})

const labels = () => screen.getAllByRole("option").map((option) => option.textContent)

describe("command palette", () => {
  it("offers each person only the screens they can open", () => {
    const hrefs = (user: object | null) => commandsFor(user).map((command) => command.href)
    expect(hrefs(student)).toContain("/dashboard?tab=goals")
    expect(hrefs(student)).not.toContain("/dashboard/admin")
    expect(hrefs({ ...student, isAdmin: true })).toContain("/dashboard/admin?tab=access")
    expect(hrefs({ role: "admin" })).toContain("/dashboard?tab=access")
    expect(hrefs({ role: "faculty" })).toContain("/dashboard?tab=availability")
    expect(hrefs(null)).toEqual(["/?chat=new", "/login", undefined])
  })

  it("finds a screen by any of its words, best names first", () => {
    expect(matchCommands(commandsFor(student), "quota")[0].href).toBe("/settings/api-keys")
    expect(matchCommands(commandsFor(student), "se")[0].label).toBe("Settings")
  })

  it("goes to the chosen screen from the keyboard", () => {
    const onClose = vi.fn()
    render(<CommandPalette onClose={onClose} />)
    const box = screen.getByRole("combobox")
    fireEvent.change(box, { target: { value: "dashboard" } })
    expect(labels()?.slice(0, 2)).toEqual(["Timetable", "Study goals"])
    fireEvent.keyDown(box, { key: "ArrowDown" })
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Study goals")
    fireEvent.keyDown(box, { key: "Enter" })
    expect(nav.push).toHaveBeenCalledExactlyOnceWith("/dashboard?tab=goals")
    expect(onClose).toHaveBeenCalled()
  })

  it("asks AURA what it can't find, lists recent chats, and signs out", async () => {
    localStorage.setItem("aura-threads-v3:account%3A202401001", JSON.stringify([{ id: "t 1", title: "Hostel fees", updatedAt: 1, messages: [] }]))
    render(<CommandPalette onClose={vi.fn()} />)
    fireEvent.click(screen.getByRole("option", { name: "Hostel fees" }))
    expect(nav.push).toHaveBeenCalledWith("/?chat=t%201")
    const box = screen.getByRole("combobox")
    fireEvent.change(box, { target: { value: "who runs the library" } })
    expect(labels()).toEqual(["Ask AURA: who runs the library"])
    fireEvent.keyDown(box, { key: "Enter" })
    expect(nav.push).toHaveBeenLastCalledWith("/?prompt=who%20runs%20the%20library")
    fireEvent.change(box, { target: { value: "log out" } })
    fireEvent.click(screen.getByRole("option", { name: "Sign out" }))
    await waitFor(() => expect(signOut).toHaveBeenCalled())
  })

  it("opens and closes on Ctrl+K, but not before signing in", async () => {
    const { rerender } = render(<CommandPaletteHost />)
    const press = () => act(async () => { fireEvent.keyDown(window, { key: "k", ctrlKey: true }) })
    await press()
    expect(await screen.findByRole("combobox")).toBeInTheDocument()
    await press()
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument()
    nav.pathname = "/login"
    rerender(<CommandPaletteHost />)
    await press()
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument()
  })
})

describe("a tab in the address", () => {
  function Tabs() {
    const [tab, setTab] = useUrlTab(["one", "two"] as const)
    return <button onClick={() => setTab(tab === "one" ? "two" : "one")}>{tab}</button>
  }

  it("opens the linked tab, follows a new link, and writes the address on a click", () => {
    nav.search = "tab=two"
    window.history.replaceState(null, "", "/dashboard?tab=two")
    const { rerender } = render(<Tabs />)
    const tab = screen.getByRole("button")
    expect(tab).toHaveTextContent("two")
    fireEvent.click(tab)
    expect(tab).toHaveTextContent("one")
    expect(window.location.search).toBe("")
    nav.search = ""
    rerender(<Tabs />)
    nav.search = "tab=two"
    rerender(<Tabs />)
    expect(tab).toHaveTextContent("two")
    nav.search = "tab=nonsense"
    rerender(<Tabs />)
    expect(tab).toHaveTextContent("one")
  })
})
