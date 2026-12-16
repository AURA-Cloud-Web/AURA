"use client"

import { cn } from "@/lib/utils"
import { BrandMark, type BrandMarkProps } from "./brand-mark"

export function AnimatedBrandMark({ className, ...props }: Omit<BrandMarkProps, "animated">) {
  return (
    <BrandMark
      {...props}
      animated
      className={cn("size-11 motion-safe:transition-transform motion-safe:hover:scale-[1.04]", className)}
    />
  )
}
