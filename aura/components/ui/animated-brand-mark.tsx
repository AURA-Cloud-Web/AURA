"use client"

import { cn } from "@/lib/utils"
import { BrandMark } from "./brand-mark"

interface AnimatedBrandMarkProps {
  size?: number
  className?: string
  showCharm?: boolean
  isThinking?: boolean
  isActive?: boolean
}

const HAS_EXPLICIT_SIZE_CLASS = /\b(?:size|w|h)-/
const IS_TINY_SIZE_CLASS = /\b(?:size|w|h)-[1-5](?:\b|\.)/

export function AnimatedBrandMark({
  size,
  className,
  showCharm = true,
  isThinking = false,
  isActive = false,
}: AnimatedBrandMarkProps) {
  const active = Boolean(isThinking || isActive)
  const renderCharm =
    showCharm &&
    (size !== undefined ? size >= 24 : !IS_TINY_SIZE_CLASS.test(className ?? ""))
  const useDefaultBox = size === undefined && !HAS_EXPLICIT_SIZE_CLASS.test(className ?? "")

  return (
    <div
      className={cn(
        "group relative inline-flex shrink-0 aspect-square items-center justify-center rounded-2xl transition-transform duration-300 hover:scale-[1.04] motion-reduce:transition-none motion-reduce:hover:scale-100",
        useDefaultBox && "size-11",
        className,
      )}
      style={size !== undefined ? { width: size, height: size } : undefined}
    >
      <span
        className={cn(
          "pointer-events-none absolute -inset-1 rounded-[26%] bg-blue-500/20 blur-md transition-opacity duration-300 motion-reduce:animate-none",
          active ? "opacity-100 animate-pulse" : "opacity-0 group-hover:opacity-80",
        )}
        aria-hidden="true"
      />
      <BrandMark
        size={size}
        showCharm={renderCharm}
        animated
        isThinking={active}
        className="relative z-10 size-full drop-shadow-sm"
      />
    </div>
  )
}
