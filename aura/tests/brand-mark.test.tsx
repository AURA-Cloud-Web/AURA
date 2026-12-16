import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { AnimatedBrandMark } from "@/components/ui/animated-brand-mark"
import { BrandMark } from "@/components/ui/brand-mark"

describe("BrandMark and AnimatedBrandMark", () => {
  it("resolves both Fold gradients within each mark in a conversation", () => {
    render(
      <div>
        <BrandMark className="size-8" />
        <BrandMark className="size-7" isActive />
        <AnimatedBrandMark className="size-12 md:size-14" isThinking />
      </div>,
    )

    const marks = screen.getAllByRole("img", { name: "AURA logo" })
    expect(marks).toHaveLength(3)
    const ids = new Set<string>()
    for (const mark of marks) {
      const gradients = mark.querySelectorAll("linearGradient")
      expect(gradients).toHaveLength(2)
      for (const gradient of gradients) {
        expect(ids.has(gradient.id)).toBe(false)
        ids.add(gradient.id)
        expect(mark.querySelector(`path[fill="url(#${gradient.id})"]`)).not.toBeNull()
      }
    }
  })

  it("keeps the single diamond visible even at small sizes", () => {
    const { container, rerender } = render(<BrandMark size={20} />)
    expect(container.querySelectorAll(".aura-logo-diamond")).toHaveLength(1)
    rerender(<BrandMark className="size-4" />)
    expect(container.querySelectorAll(".aura-logo-diamond")).toHaveLength(1)
  })

  it("activates the diamond only while thinking or explicitly animated", () => {
    const { container, rerender } = render(<BrandMark isActive />)
    expect(container.firstElementChild).toHaveClass("brand-mark-active")
    rerender(<BrandMark />)
    expect(container.firstElementChild).not.toHaveClass("brand-mark-active")
    expect(container.firstElementChild).not.toHaveClass("aura-logo-animated")
    rerender(<AnimatedBrandMark isThinking />)
    expect(container.firstElementChild).toHaveClass("aura-logo-animated", "brand-mark-active")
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
