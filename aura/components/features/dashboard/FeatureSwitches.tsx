"use client"

import { useCallback, useEffect, useState } from "react"
import { ToggleRight } from "lucide-react"
import { RowsSkeleton } from "@/components/ui/skeleton"
import { toastError, toastSuccess } from "@/lib/toast"
import { cn } from "@/lib/utils"

interface Feature {
  name: string
  label: string
  description: string
  is_on: boolean
  changed_by: string | null
  changed_at: string | null
}

async function readFeatures(res: Response): Promise<Feature[]> {
  const body = await res.json().catch(() => null)
  if (!res.ok || !Array.isArray(body?.features)) throw new Error()
  return body.features
}

/** On and off for whole features, for everybody, without a deploy. */
export function FeatureSwitches() {
  const [features, setFeatures] = useState<Feature[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setFeatures(await readFeatures(await fetch("/api/admin/features", { cache: "no-store" })))
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }, [])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load()
  }, [load])

  const change = async ({ name, label, is_on }: Feature) => {
    setBusy(name)
    try {
      setFeatures(await readFeatures(await fetch(`/api/admin/features/${name}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ on: !is_on }),
      })))
      toastSuccess(`${label}: ${is_on ? "off" : "on"}`)
    } catch {
      toastError(`Could not change ${label.toLowerCase()}. Please try again.`)
    } finally {
      setBusy(null)
    }
  }

  return (
    <section aria-labelledby="features-heading" className="rounded-2xl border border-border bg-card p-5">
      <h2 id="features-heading" className="flex items-center gap-2 text-base font-bold text-aura-navy">
        <ToggleRight className="size-5 text-aura-cobalt" /> Features
      </h2>
      <p className="mb-4 mt-1 text-xs text-aura-slate">
        Switching one off applies to everybody within half a minute. People who use it are told it is paused.
      </p>
      {failed ? (
        <p role="alert" className="text-xs text-destructive">
          Could not load the features.{" "}
          <button type="button" onClick={() => void load()} className="font-semibold underline">Retry</button>
        </p>
      ) : features === null ? (
        <RowsSkeleton label="Loading features…" rows={4} className="p-0" />
      ) : (
        <ul className="divide-y divide-border rounded-xl border border-border">
          {features.map((feature) => (
            <li key={feature.name} className="flex items-center justify-between gap-4 p-4">
              <div className="min-w-0">
                <p id={`feature-${feature.name}`} className="text-sm font-semibold text-aura-navy">{feature.label}</p>
                <p className="mt-0.5 text-xs leading-relaxed text-aura-slate">{feature.description}</p>
                {feature.changed_at ? (
                  <p className="mt-1 text-[11px] text-quiet">
                    Changed by {feature.changed_by} on {new Date(feature.changed_at).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}
                  </p>
                ) : null}
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={feature.is_on}
                aria-labelledby={`feature-${feature.name}`}
                disabled={busy !== null}
                onClick={() => void change(feature)}
                className={cn(
                  "relative h-7 w-12 shrink-0 rounded-full border transition-colors disabled:opacity-60",
                  feature.is_on ? "border-primary bg-primary" : "border-aura-border-strong bg-muted",
                )}
              >
                <span className={cn(
                  "absolute left-0.5 top-0.5 size-5.5 rounded-full bg-white shadow-sm transition-transform",
                  feature.is_on && "translate-x-5",
                )} />
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
