import { readApiErrorMessage } from "@/lib/api/calendar-bookings-client"

export type RatedCategory = "professor" | "course" | "food"
export type PulseCategory = RatedCategory | "hostel"

export interface PulseSubject {
  id: string
  category: PulseCategory
  code: string | null
  title: string
}

export interface RatedSubject extends PulseSubject {
  category: RatedCategory
  dish: string | null
  n: number
  /** Nothing until enough students have reviewed it. */
  rating: number | null
}

export interface HostelIssue {
  id: number
  place: string
  kind: string
  location: string
  summary: string
  confirmations: number
  resolved_votes: number
  created_at: string
  i_confirmed: boolean
  i_resolved: boolean
}

export interface PulseBoard extends Record<RatedCategory, RatedSubject[]> {
  min_reviews: number
  issues: HostelIssue[]
}

export interface SubjectReviews extends RatedSubject {
  details: Partial<Record<"workload" | "grading" | "exams", number>>
  reviews: { id: number; rating: number; body: string; dish: string | null; month: string }[]
}

export interface PulseDraft {
  id: string
  body: string
  rating: number | null
  dish: string | null
  location: string | null
}

export const ISSUE_KINDS = [
  { value: "wifi", label: "Wi-Fi", words: "wifi internet net network" },
  { value: "water", label: "Water", words: "pani cooler tap" },
  { value: "electricity", label: "Electricity", words: "power light bijli fan" },
  { value: "hygiene", label: "Cleaning", words: "hygiene dirty safai washroom" },
  { value: "washing_machine", label: "Washing machine", words: "laundry" },
  { value: "other", label: "Something else", words: "other" },
]

/** This many students have to say a problem is fixed before it closes. */
export const FIXED_VOTES = 3

export class PulseRequestError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
  }
}

export async function pulse<T>(path = "", init?: { method: "POST" | "DELETE"; body?: unknown; signal?: AbortSignal } | { method?: "GET"; signal?: AbortSignal }): Promise<T> {
  const body = init && "body" in init ? init.body : undefined
  const res = await fetch(`/api/pulse${path}`, {
    method: init?.method ?? "GET",
    cache: "no-store",
    signal: init?.signal,
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  })
  if (!res.ok) throw new PulseRequestError(await readApiErrorMessage(res, "Something went wrong. Please try again."), res.status)
  return (await res.json()) as T
}

export const findSubjects = (text: string, category?: PulseCategory, signal?: AbortSignal) =>
  pulse<{ subjects: PulseSubject[] }>(`/subjects?${new URLSearchParams({ q: text, ...(category ? { category } : {}) })}`, { signal })
    .then((found) => found.subjects)

/** "IT314, Software Engineering", or the title when there is no code. */
export const nameOf = (subject: Pick<PulseSubject, "code" | "title">) =>
  subject.code && subject.code !== subject.title ? `${subject.code}, ${subject.title}` : subject.title
