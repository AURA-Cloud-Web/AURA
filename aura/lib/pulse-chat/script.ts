import type { Choice, Talk } from "@/hooks/use-guided-chat"
import { attempt, confirmStep, NO, save } from "@/lib/booking-chat/steps"
import { findSubjects, ISSUE_KINDS, nameOf, pulse, type PulseCategory, type PulseDraft, type PulseSubject, type SubjectReviews } from "@/lib/pulse"

export const PULSE_TOPICS = ["professor", "course", "food", "hostel"] as const

const SEE_PULSE = { href: "/pulse", label: "See Campus Pulse" }

const TOPIC_CHOICES: Choice<PulseCategory>[] = [
  { label: "Review a professor", value: "professor", words: "prof teacher teaching faculty sir maam" },
  { label: "Review a course", value: "course", words: "subject class" },
  { label: "Review campus food", value: "food", words: "canteen mess dish khana" },
  { label: "Report a hostel problem", value: "hostel", words: "issue broken wing room" },
]

const RATINGS: Choice<number>[] = [
  { label: "5, excellent", value: 5, words: "best" },
  { label: "4, good", value: 4, words: "accha" },
  { label: "3, okay", value: 3, words: "average theek" },
  { label: "2, poor", value: 2 },
  { label: "1, bad", value: 1, words: "worst kharab" },
]

const COMMENT_HINTS: Record<PulseCategory, string> = {
  professor: "How was the teaching? Keep it about the classes, not the person.",
  course: "What should the next student know? The workload, grading and exams all help.",
  food: "How was it?",
  hostel: "What exactly is wrong?",
}

const commentCheck = (text: string) =>
  text.length < 10 ? "Please write a little more, at least 10 letters." : text.length > 1000 ? "Please keep it under 1,000 letters." : undefined

/** Nothing when the person would rather not. */
async function pickSubject(talk: Talk, category: PulseCategory): Promise<PulseSubject | undefined> {
  if (category === "food" || category === "hostel") {
    for (;;) {
      const places = await attempt(talk, findSubjects("", category), "Getting the list…")
      if (places?.length) return talk.choose(category === "food" ? "Where did you eat?" : "Which wing is it?", places.map((value) => ({ label: value.title, value })))
      if (places) {
        talk.say("There is nothing on the list yet, so this can't be saved right now.")
        return undefined
      }
      if (await talk.choose("What would you like to do?", [{ label: "Try again", value: false }, { label: "Leave it", value: true, words: NO }])) return undefined
    }
  }
  let question = category === "course" ? "Which course? Type its code or name." : "Who taught you? Type their name."
  for (;;) {
    const typed = await talk.ask(question, {
      placeholder: category === "course" ? "IT314 or Software Engineering" : "Name of the professor",
      check: (text) => (text.length < 2 ? "Please type at least two letters." : undefined),
    })
    const found = await attempt(talk, findSubjects(typed, category), "Searching…")
    if (found?.length) {
      const chosen = await talk.choose<PulseSubject | null>("Which one do you mean?", [
        ...found.slice(0, 8).map((value) => ({ label: value.code ?? value.title, detail: value.code ? value.title : undefined, value })),
        { label: "Search again", value: null },
      ])
      if (chosen) return chosen
      question = "Okay, what should I look for?"
    } else {
      question = found ? `I couldn't find "${typed}". Try another spelling.` : "Please type it again."
    }
  }
}

async function write(talk: Talk, subject: PulseSubject) {
  const { category } = subject
  const hostel = category === "hostel"
  const issueType = hostel ? await talk.choose("What is the problem with?", ISSUE_KINDS) : ""
  const location = hostel
    ? await talk.ask(`Where in ${subject.title}?`, {
      placeholder: "Second floor, near the stairs",
      check: (text) => (text.length > 128 ? "Please keep it short." : undefined),
    })
    : ""
  const dish = category === "food"
    ? await talk.ask("What did you have?", {
      placeholder: "Masala dosa",
      choices: [{ label: "Skip", value: "", words: `${NO} none nothing` }],
      check: (text) => (text.length > 60 ? "Please type just the dish." : undefined),
    })
    : ""
  const rating = hostel ? undefined : await talk.choose("How would you rate it?", RATINGS, (typed) => {
    const picked = Number(/^\s*([1-5])\s*(?:\/\s*5)?\s*$/.exec(typed)?.[1])
    return picked || undefined
  })

  let question = COMMENT_HINTS[category]
  for (;;) {
    const text = await talk.ask(question, { placeholder: "Write in your own words…", check: commentCheck })
    question = "Write it again in your own words."
    const draft = await save(talk, () => pulse<PulseDraft>("/drafts", {
      method: "POST",
      body: { subject: subject.id, text, rating, dish, issue_type: issueType, location },
    }), "Change the text", "Checking your text…")
    if (draft === "change") continue
    if (!draft) return
    const head = hostel
      ? `${ISSUE_KINDS.find((kind) => kind.value === issueType)?.label}, ${subject.title}, ${location}`
      : `${nameOf(subject)}${draft.dish ? `, ${draft.dish}` : ""}\n${draft.rating} out of 5`
    const sure = await confirmStep(
      talk,
      `This is what other students will read. Your name is not on it.\n\n${head}\n\n${draft.body}`,
      hostel ? "Report it" : "Post it",
      "Write it again",
    )
    if (sure === "change") continue
    if (sure === "no") {
      await pulse(`/drafts/${draft.id}`, { method: "DELETE" }).catch(() => undefined)
      talk.say("Okay, nothing was posted.")
      return
    }
    const posted = await save(talk, () => pulse(`/drafts/${draft.id}/publish`, { method: "POST" }), "Write it again")
    if (posted === "change") continue
    if (posted) {
      talk.say(hostel
        ? "Reported. Others in your wing can now add that they have the same problem."
        : `Posted without your name. If you review it again ${category === "food" ? "today" : "this term"}, the new review replaces this one.`, SEE_PULSE)
    }
    return
  }
}

/** `about` skips the first question, and `id` the second. */
export async function pulseScript(talk: Talk, start: { about?: PulseCategory; id?: string } = {}) {
  let question = "Hi! Share what other students should know. Your name is never shown. What is it about?"
  let { about, id } = start
  for (;;) {
    let subject: PulseSubject | undefined
    if (id) {
      subject = await attempt(talk, pulse<SubjectReviews>(`/subject?${new URLSearchParams({ id })}`), "One moment…")
      if (subject) talk.say(`Let's review ${nameOf(subject)}.`)
    } else if (about) {
      talk.say("Hi! Your name is never shown.")
    }
    if (!subject) {
      about ??= await talk.choose(question, TOPIC_CHOICES)
      subject = await pickSubject(talk, about)
    }
    if (subject) await write(talk, subject)
    about = id = undefined
    question = "Anything else to share?"
  }
}
