/**
 * One way to write dates and numbers. Without a fixed locale the same page said 12/18/2026 to
 * one admin and 18/12/2026 to another. Times are the campus's, wherever the reader is.
 */
const LOCALE = "en-IN"
const timeZone = "Asia/Kolkata"

const day = new Intl.DateTimeFormat(LOCALE, { timeZone, day: "numeric", month: "short", year: "numeric" })
const moment = new Intl.DateTimeFormat(LOCALE, { timeZone, day: "numeric", month: "short", hour: "numeric", minute: "2-digit", second: "2-digit" })
const plain = new Intl.NumberFormat(LOCALE)

const show = (format: Intl.DateTimeFormat, iso: string) => {
  const at = new Date(iso)
  return Number.isNaN(at.getTime()) ? "" : format.format(at)
}

/** 18 Dec 2026 */
export const formatDay = (iso: string) => show(day, iso)
/** 18 Dec, 4:05:09 pm */
export const formatMoment = (iso: string) => show(moment, iso)
/** 1,23,456 */
export const formatCount = (n: number) => plain.format(n)
