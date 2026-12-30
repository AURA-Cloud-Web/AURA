import { ArrowUpRight } from "lucide-react"

/** Questions that open the chat with the answer on its way. */
export function AskAura({ prompts, onSelect }: { prompts: readonly string[]; onSelect: (prompt: string) => void }) {
  return (
    <section aria-label="Ask AURA" className="rounded-2xl border border-border bg-card p-2">
      <h2 className="px-3 pb-1 pt-2.5 text-base font-semibold tracking-tight text-foreground">Ask AURA</h2>
      <ul>
        {prompts.map((prompt) => (
          <li key={prompt}>
            <button
              type="button"
              onClick={() => onSelect(prompt)}
              className="group flex min-h-10 w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left text-sm text-aura-navy-soft transition-colors hover:bg-accent hover:text-accent-foreground"
            >
              {prompt}
              <ArrowUpRight className="size-4 shrink-0 text-quiet group-hover:text-accent-foreground" aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}
