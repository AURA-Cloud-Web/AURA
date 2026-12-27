import { act, fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { FeatureSwitches } from "@/components/features/dashboard/FeatureSwitches"
import { pausedFeatureResponse } from "@/lib/api/paused-feature"
import { jsonResponse } from "./helpers/test-utils"

describe("feature switches", () => {
  it("switches a feature off and keeps the old state when that fails", async () => {
    let on = true
    let broken = false
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === "PUT") {
        if (broken) return jsonResponse({ error: "Backend unavailable" }, 502)
        on = JSON.parse(String(init.body)).on
      }
      return jsonResponse({ features: [
        { name: "voice", label: "Voice input", description: "Speak.", is_on: on, changed_by: null, changed_at: null },
      ] })
    })
    global.fetch = fetchMock as never
    render(<FeatureSwitches />)
    const toggle = await screen.findByRole("switch", { name: "Voice input" })
    expect(toggle).toBeChecked()
    await act(async () => { fireEvent.click(toggle) })
    expect(toggle).not.toBeChecked()
    expect(fetchMock).toHaveBeenLastCalledWith("/api/admin/features/voice", expect.objectContaining({ body: '{"on":false}' }))
    broken = true
    await act(async () => { fireEvent.click(toggle) })
    expect(toggle).not.toBeChecked()
  })

  it("passes on what the backend says about a paused feature, and only then", async () => {
    const detail = "Voice input is paused right now. Please type your question."
    const res = await pausedFeatureResponse(Response.json({ detail }, { status: 403, headers: { "X-Error-Code": "FEATURE_PAUSED" } }))
    expect(res?.status).toBe(403)
    expect(await res?.json()).toEqual({ error: detail })
    expect(await pausedFeatureResponse(Response.json({ detail }, { status: 403 }))).toBeNull()
  })
})
