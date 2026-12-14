import { describe, expect, it, vi, beforeEach } from "vitest"
import { render, screen } from "@testing-library/react"
import { EmptyState } from "@/components/features/chat-ui/EmptyState"
import { GET as timetableChangesGet } from "@/app/api/timetable/changes/route"
import { GET as adminQueriesGet } from "@/app/api/admin/queries/route"

vi.mock("next-auth", () => ({
  getServerSession: vi.fn(),
}))

vi.mock("next-auth/react", () => ({
  useSession: () => ({ data: { user: { role: "guest" } }, status: "unauthenticated" }),
}))

vi.mock("@/lib/auth/internal-jwt", () => ({
  signInternalJwt: () => "mock-jwt",
  signSessionInternalJwt: (u: { erpId?: string | null; role?: string } | null | undefined) =>
    u?.erpId && u?.role ? "mock-jwt" : null,
}))

import { getServerSession } from "next-auth"

describe("Black-Box QA Frontend Regressions", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    })
  })

  it("unwraps backend JSON detail instead of double-encoding JSON error strings", async () => {
    vi.mocked(getServerSession).mockResolvedValue({
      user: { erpId: "ADM123", role: "admin", email: "demo.admin@dau.ac.in" },
    } as never)

    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ detail: "Admin access required." }), { status: 403 })),
    )

    const adminRes = await adminQueriesGet(new Request("http://localhost:3000/api/admin/queries"))
    expect(adminRes.status).toBe(403)
    expect(await adminRes.json()).toEqual({ error: "Admin access required." })

    vi.mocked(getServerSession).mockResolvedValue({
      user: { erpId: "FAC123", role: "faculty", email: "demo.faculty@dau.ac.in" },
    } as never)
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ detail: "Only students have a personal timetable." }), { status: 403 })),
    )

    const ttRes = await timetableChangesGet()
    expect(ttRes.status).toBe(403)
    expect(await ttRes.json()).toEqual({ error: "Only students have a personal timetable." })
  })

  it("renders all starter prompt cards cleanly in EmptyState", () => {
    render(<EmptyState onSelectPrompt={vi.fn()} />)
    expect(screen.getByText("What programs does DAU offer?")).toBeInTheDocument()
    expect(screen.getByText("Tell me about campus hostel facilities.")).toBeInTheDocument()
    expect(screen.getByText("What scholarships are available?")).toBeInTheDocument()
  })
})
