"use client"

import { useId, useMemo, useState, type KeyboardEvent } from "react"
import { usePathname, useRouter } from "next/navigation"
import { useSession } from "next-auth/react"
import { CornerDownLeft, LogOut, MessageSquare, MoveRight, Search, SunMoon } from "lucide-react"

import { Dialog } from "@/components/ui/dialog"
import { commandsFor, matchCommands, type Command } from "@/lib/commands"
import { signOutHere } from "@/lib/sign-out"
import { toggleTheme } from "@/lib/theme"
import { cn } from "@/lib/utils"

const iconOf = (command: Command) =>
  command.action === "theme" ? SunMoon : command.action === "sign-out" ? LogOut
    : command.group === "Chats" ? MessageSquare : MoveRight

export function CommandPalette({ onClose }: { onClose: () => void }) {
  const { data: session } = useSession()
  const router = useRouter()
  const pathname = usePathname()
  const listId = useId()
  const [typed, setTyped] = useState("")
  const [active, setActive] = useState(0)

  const commands = useMemo(() => commandsFor(session?.user), [session?.user])
  const found = useMemo(() => {
    const matches = matchCommands(commands, typed)
    const question = typed.trim()
    // In the chat itself the question box is right there.
    if (question && pathname !== "/") {
      matches.push({
        id: "ask", label: `Ask AURA: ${question}`, group: "Actions", href: `/?prompt=${encodeURIComponent(question)}`,
      })
    }
    return matches
  }, [commands, typed, pathname])
  const current = Math.min(active, found.length - 1)

  const run = (command: Command) => {
    onClose()
    if (command.action === "theme") toggleTheme()
    else if (command.action === "sign-out") void signOutHere()
    else if (command.href) router.push(command.href)
  }

  const onKeyDown = (event: KeyboardEvent) => {
    if (!found.length || event.nativeEvent.isComposing) return
    const next = { ArrowDown: current + 1, ArrowUp: current - 1, Home: 0, End: found.length - 1 }
    if (event.key === "Enter") {
      event.preventDefault()
      run(found[current])
    } else if (Object.hasOwn(next, event.key) && !(typed && (event.key === "Home" || event.key === "End"))) {
      event.preventDefault()
      const index = (next[event.key as keyof typeof next] + found.length) % found.length
      setActive(index)
      document.getElementById(`${listId}-${index}`)?.scrollIntoView?.({ block: "nearest" })
    }
  }

  return (
    <Dialog label="Search and go to" onClose={onClose}
      className="mx-auto mb-auto mt-[12vh] w-[min(94vw,36rem)] rounded-2xl border border-border p-0 shadow-2xl">
      <div className="flex items-center gap-3 border-b border-border px-4">
        <Search className="size-4 shrink-0 text-quiet" />
        <input
          autoFocus
          type="text"
          role="combobox"
          aria-expanded
          aria-controls={listId}
          aria-activedescendant={found.length ? `${listId}-${current}` : undefined}
          aria-label="Search screens, chats and actions"
          placeholder="Search screens, chats and actions…"
          autoComplete="off"
          value={typed}
          onChange={(event) => { setTyped(event.target.value); setActive(0) }}
          onKeyDown={onKeyDown}
          className="h-13 w-full bg-transparent text-sm text-aura-navy outline-none placeholder:text-aura-slate"
        />
      </div>
      <div id={listId} role="listbox" aria-label="Results" className="chat-v2-scroll max-h-[min(24rem,55vh)] overflow-y-auto p-2">
        {found.map((command, index) => {
          const Icon = iconOf(command)
          return (
            <div key={command.id}>
              {command.group !== found[index - 1]?.group ? (
                <p aria-hidden className="px-3 pb-1 pt-2 text-xs font-semibold text-aura-slate">{command.group}</p>
              ) : null}
              <div
                id={`${listId}-${index}`}
                role="option"
                aria-selected={index === current}
                onMouseMove={() => setActive(index)}
                onClick={() => run(command)}
                className={cn(
                  "flex min-h-10 cursor-pointer items-center gap-3 rounded-lg px-3 text-sm",
                  index === current ? "bg-accent text-accent-foreground" : "text-aura-navy-soft",
                )}
              >
                <Icon className="size-4 shrink-0" />
                <span className="min-w-0 flex-1 truncate">{command.label}</span>
                {index === current ? <CornerDownLeft aria-hidden className="size-3.5 shrink-0" /> : null}
              </div>
            </div>
          )
        })}
        {found.length === 0 ? <p className="px-3 py-6 text-center text-sm text-aura-slate">Nothing matches.</p> : null}
      </div>
    </Dialog>
  )
}
