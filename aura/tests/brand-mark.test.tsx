import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { AnimatedBrandMark } from "@/components/ui/animated-brand-mark"
import { BrandMark } from "@/components/ui/brand-mark"

describe("BrandMark and AnimatedBrandMark", () => {
  it("scopes SVG gradient, filter, and clipPath IDs uniquely across multiple instances", () => {
    const { container } = render(
      <div>
        <BrandMark className="size-8" />
        <BrandMark className="size-7" isActive />
        <AnimatedBrandMark className="size-12 md:size-14" isThinking />
      </div>,
    )

    const svgs = screen.getAllByRole("img", { name: "AURA 2.0 Logo" })
    expect(svgs).toHaveLength(3)

    const defsIds = Array.from(container.querySelectorAll("defs [id]")).map((el) => el.id)
    expect(defsIds.length).toBeGreaterThan(30)
    expect(new Set(defsIds).size).toBe(defsIds.length)
  })

  it("hides the fine Nimbu & Mirchi charm below 24px or when showCharm is false", () => {
    const { container, rerender } = render(<BrandMark size={20} />)
    expect(container.querySelector(".aura-logo-charm")).toBeNull()

    rerender(<BrandMark className="size-4" />)
    expect(container.querySelector(".aura-logo-charm")).toBeNull()

    rerender(<BrandMark size={36} showCharm={false} />)
    expect(container.querySelector(".aura-logo-charm")).toBeNull()

    rerender(<BrandMark size={36} />)
    expect(container.querySelector(".aura-logo-charm")).not.toBeNull()

    rerender(<BrandMark className="size-8" />)
    expect(container.querySelector(".aura-logo-charm")).not.toBeNull()
  })

  it("applies active streaming and layered motion classes cleanly", () => {
    const { container } = render(
      <div>
        <BrandMark className="size-8" isActive />
        <AnimatedBrandMark className="size-12 md:size-14" isThinking />
      </div>,
    )

    const roots = container.querySelectorAll(".aura-logo-root")
    expect(roots).toHaveLength(2)
    expect(roots[0]).toHaveClass("brand-mark-active", "aura-logo-is-active")
    expect(roots[1]).toHaveClass("aura-logo-animated", "brand-mark-active", "aura-logo-is-active")
    expect(container.querySelectorAll(".aura-logo-spark").length).toBe(8)
  })

  it("preserves Tailwind responsive sizing when numeric size is omitted", () => {
    const { container, rerender } = render(<AnimatedBrandMark className="size-12 md:size-14" />)
    const wrapper = container.firstElementChild as HTMLElement
    expect(wrapper).toHaveClass("size-12", "md:size-14")
    expect(wrapper.style.width).toBe("")

    rerender(<AnimatedBrandMark size={48} />)
    const fixedWrapper = container.firstElementChild as HTMLElement
    expect(fixedWrapper.style.width).toBe("48px")
    expect(fixedWrapper.style.height).toBe("48px")
  })
})
