"use client"

import { useCallback, useEffect, useRef, useState } from "react"

export interface Choice<T = unknown> {
  label: string
  value: T
  detail?: string
  /** Other words someone may type for it. */
  words?: string
}

export interface ChatLine {
  id: number
  from: "aura" | "you"
  text: string
  link?: { href: string; label: string }
}

interface Question {
  choices: Choice[]
  placeholder: string
  input: "text" | "date"
  min?: string
}

type Reply = { choice: Choice } | { text: string }

interface AskOptions {
  placeholder?: string
  input?: "text" | "date"
  min?: string
  choices?: Choice<string>[]
  /** What is wrong with the answer, or nothing when it is fine. */
  check?: (text: string) => string | undefined
}

/** What a script can do in the conversation. Each step waits for the one before it. */
export interface Talk {
  say: (text: string, link?: ChatLine["link"]) => void
  /** Ask for one of these. `other` may turn different typed words into an answer. */
  choose: <T>(text: string, choices: Choice<T>[], other?: (typed: string) => T | undefined) => Promise<T>
  /** Ask for words, with optional ready-made answers. */
  ask: (text: string, options?: AskOptions) => Promise<string>
  /** Show that AURA is busy until this is done. */
  wait: <T>(work: Promise<T>, doing?: string) => Promise<T>
}

const wordsOf = (text: string) => text.toLowerCase().replace(/['’]/g, "").match(/[\p{L}\p{N}:]+/gu) ?? []

/** The one choice whose name holds every typed word. Two that fit are no answer. */
export function matchChoice<T>(choices: Choice<T>[], typed: string): Choice<T> | undefined {
  const asked = wordsOf(typed)
  if (!asked.length) return undefined
  const fits = (test: (has: string, word: string) => boolean) => choices.filter((choice) => {
    const has = wordsOf(`${choice.label} ${choice.words ?? ""}`)
    return asked.every((word) => has.some((one) => test(one, word)))
  })
  const exact = fits((has, word) => has === word)
  const found = exact.length ? exact : fits((has, word) => word.length > 2 && has.startsWith(word))
  return found.length === 1 ? found[0] : undefined
}

const MENU = /^(main )?menu$|^(start over|restart|stop|exit|quit)$/i

/** Never settles, so a script that was left behind does nothing more. */
const forever = <T,>() => new Promise<T>(() => {})

/**
 * Runs a scripted conversation: the script asks, the person taps or types.
 * Starting again leaves the old script waiting for good, so it can't act later.
 */
export function useGuidedChat(script: (talk: Talk, again: boolean) => Promise<void>) {
  const [lines, setLines] = useState<ChatLine[]>([])
  const [question, setQuestion] = useState<Question | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const run = useRef(0)
  const nextId = useRef(0)
  const answer = useRef<((reply: Reply) => void) | null>(null)

  const add = useCallback((line: Omit<ChatLine, "id">) => {
    nextId.current += 1
    const id = nextId.current
    setLines((prev) => [...prev, { ...line, id }])
  }, [])

  const begin = useCallback((again: boolean) => {
    run.current += 1
    const mine = run.current
    const live = () => run.current === mine
    answer.current = null
    setQuestion(null)
    setBusy(null)

    const listen = (next: Question) => new Promise<Reply>((resolve) => {
      if (!live()) return
      answer.current = resolve
      setQuestion(next)
    })

    const talk: Talk = {
      say: (text, link) => { if (live()) add({ from: "aura", text, link }) },
      choose: async (text, choices, other) => {
        talk.say(text)
        for (;;) {
          const reply = await listen({ choices, placeholder: "Tap an option or type it…", input: "text" })
          if ("choice" in reply) return (reply.choice as (typeof choices)[number]).value
          const found = matchChoice(choices, reply.text)
          if (found) return found.value
          const value = other?.(reply.text)
          if (value !== undefined) return value
          talk.say("I didn't get that. Please pick one of the options.")
        }
      },
      ask: async (text, { placeholder = "Type your answer…", input = "text", min, choices = [], check } = {}) => {
        talk.say(text)
        for (;;) {
          const reply = await listen({ choices, placeholder, input, min })
          if ("choice" in reply) return reply.choice.value as string
          const typed = reply.text.toLowerCase()
          const ready = choices.find((one) => one.label.toLowerCase() === typed || one.words?.split(" ").includes(typed))
          if (ready) return ready.value
          const problem = check?.(reply.text)
          if (!problem) return reply.text
          talk.say(problem)
        }
      },
      wait: async (work, doing = "One moment…") => {
        if (!live()) return forever()
        setBusy(doing)
        try {
          const result = await work
          return live() ? result : await forever()
        } catch (err) {
          if (!live()) return forever()
          throw err
        } finally {
          if (live()) setBusy(null)
        }
      },
    }
    void script(talk, again)
  }, [add, script])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLines([])
    begin(false)
    return () => { run.current += 1 }
  }, [begin])

  const reply = useCallback((given: Reply) => {
    const resolve = answer.current
    if (!resolve) return
    add({ from: "you", text: "choice" in given ? given.choice.label : given.text })
    answer.current = null
    setQuestion(null)
    if ("text" in given && MENU.test(given.text)) begin(true)
    else resolve(given)
  }, [add, begin])

  return {
    lines,
    question,
    busy,
    pick: useCallback((choice: Choice) => reply({ choice }), [reply]),
    send: useCallback((text: string) => { if (text.trim()) reply({ text: text.trim() }) }, [reply]),
    restart: useCallback(() => begin(true), [begin]),
  }
}
