"use client"

import { useId } from "react"
import { cn } from "@/lib/utils"

export interface BrandMarkProps {
  size?: number
  className?: string
  isActive?: boolean
  isThinking?: boolean
  animated?: boolean
}

const HAS_EXPLICIT_SIZE_CLASS = /\b(?:size|w|h)-/

export function BrandMark({
  size,
  className,
  isActive = false,
  isThinking = false,
  animated = false,
}: BrandMarkProps) {
  // Several marks can appear in the same conversation. Keep paint URLs local.
  const id = useId()
  const active = isActive || isThinking

  return (
    <span
      className={cn(
        "aura-logo-root inline-flex aspect-square shrink-0 select-none",
        animated && "aura-logo-animated",
        active && "brand-mark-active",
        size === undefined && !HAS_EXPLICIT_SIZE_CLASS.test(className ?? "") && "size-9",
        className,
      )}
      style={size !== undefined ? { width: size, height: size } : undefined}
    >
      <svg viewBox="0 0 100 100" fill="none" className="size-full" role="img" aria-label="AURA logo">
        <defs>
          <linearGradient id={`${id}-sun`} x1=".25" y1="0" x2=".7" y2="1">
            <stop stopColor="var(--fold-sun)" />
            <stop offset="1" stopColor="var(--fold-orange)" />
          </linearGradient>
          <linearGradient id={`${id}-leaf`} x1="0" y1="1" x2=".45" y2="0">
            <stop stopColor="var(--fold-leaf)" />
            <stop offset="1" stopColor="var(--fold-green)" />
          </linearGradient>
        </defs>
        <path
          fill={`url(#${id}-leaf)`}
          d="M4 85 39 14Q41 10 46 10H60L31 70 48 63 55 76 12 92Q1 96 4 85Z"
        />
        <path fill="var(--fold-green-shade)" d="m31 70 17-7 7 13-42 16Z" />
        <path
          fill={`url(#${id}-sun)`}
          d="M39 14Q41 10 46 10H58Q62 10 64 14L97 84Q100 91 93 91H76Q72 91 70 87L47 37Q43 27 39 14Z"
        />
        <path fill="var(--fold-orange-shade)" opacity=".55" d="M39 14Q42 10 46 10H57L45 35Z" />
        <path className="aura-logo-diamond" fill="var(--fold-green)" d="M75 16 85 6 95 16 85 26Z" />
      </svg>
    </span>
  )
}
