import Link from "next/link"
import type { NavItem } from "@/lib/workspace-nav"
import { cn } from "@/lib/utils"

/** The bar at the bottom of every signed-in page on phones and small tablets. */
export function MobileNav({ items, className }: { items: NavItem[]; className?: string }) {
  return (
    <nav
      aria-label="Mobile navigation"
      className={cn(
        "z-40 flex h-[calc(4rem+env(safe-area-inset-bottom))] items-center justify-around border-t border-border bg-card/95 px-2 pb-[env(safe-area-inset-bottom)] backdrop-blur-md lg:hidden",
        className,
      )}
    >
      {items.map(({ href, short, icon: Icon, active }) => (
        <Link
          key={href}
          href={href}
          aria-current={active ? "page" : undefined}
          className={cn(
            "flex flex-1 flex-col items-center justify-center gap-1 rounded-xl py-1.5 text-2xs font-medium transition-colors",
            active ? "text-foreground" : "text-quiet",
          )}
        >
          <span
            className={cn(
              "flex h-7 w-14 items-center justify-center rounded-full transition-colors",
              active && "bg-accent text-accent-foreground",
            )}
          >
            <Icon className="size-5" />
          </span>
          <span>{short}</span>
        </Link>
      ))}
    </nav>
  )
}
