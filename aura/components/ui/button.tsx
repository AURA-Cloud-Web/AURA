import type { ComponentProps } from "react"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

/** The site's one set of buttons. For a link that looks like a button, use buttonVariants on it. */
const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-lg border font-medium transition-colors disabled:pointer-events-none disabled:opacity-50 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        /** The one main action of a screen. */
        default: "border-transparent bg-primary font-semibold text-primary-foreground hover:bg-action-hover",
        outline: "border-input bg-card text-aura-navy-soft hover:border-hover-line hover:bg-accent hover:text-accent-foreground",
        ghost: "border-transparent text-aura-slate hover:bg-muted hover:text-foreground",
        destructive: "border-transparent text-destructive hover:bg-red-50",
      },
      size: {
        default: "h-9 px-4 text-sm pointer-coarse:h-11 [&_svg]:size-4",
        sm: "h-8 px-3 text-xs pointer-coarse:h-10 [&_svg]:size-3.5",
        icon: "size-9 pointer-coarse:size-11 [&_svg]:size-4",
      },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
)

function Button({
  className,
  variant,
  size,
  type = "button",
  ...props
}: ComponentProps<"button"> & VariantProps<typeof buttonVariants>) {
  return <button type={type} className={cn(buttonVariants({ variant, size }), className)} {...props} />
}

export { Button, buttonVariants }
