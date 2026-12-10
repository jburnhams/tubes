// The break schedule, as the form edits it: the same `YYYY-MM-DD=minutes` text the server keeps in the setting break_schedule and reads in
// src/tubes/breaks.py, whose rules these functions repeat for the form (the server alone decides what a break really waits: GET /api/break).
// Dates stay ISO strings, which sort as text, so no time zone enters into it; days are counted from UTC midnights for the same reason.

export type Entry = { date: string; minutes: number }

const DAY = 86_400_000
const day = (iso: string) => Date.parse(`${iso}T00:00:00Z`) / DAY

/** Whether `iso` is a real calendar date written `YYYY-MM-DD` (2026-02-30 is not). */
export function isDate(iso: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(iso) && new Date(`${iso}T00:00:00Z`).toISOString().startsWith(iso)
}

/** The entries of the setting's text; anything the server would not have saved is left out. */
export function parseSchedule(text: string): Entry[] {
  const found: Entry[] = []
  for (const item of text.split(',')) {
    const [date = '', minutes = ''] = item.trim().split('=')
    const n = Number(minutes)
    if (isDate(date.trim()) && minutes.trim() && Number.isFinite(n)) found.push({ date: date.trim(), minutes: n })
  }
  return found.reduce<Entry[]>((all, e) => setDay(all, e.date, e.minutes), [])
}

/** The text to save: sorted by date, one entry a day. */
export function formatSchedule(entries: Entry[]): string {
  return sorted(entries).map(e => `${e.date}=${e.minutes}`).join(',')
}

const sorted = (entries: Entry[]) => [...entries].sort((a, b) => a.date.localeCompare(b.date))

/** The entries with `date` set to `minutes`: a day already there is overridden, never doubled, and the list stays in date order. */
export function setDay(entries: Entry[], date: string, minutes: number): Entry[] {
  return sorted([...entries.filter(e => e.date !== date), { date, minutes }])
}

/** The entries without `date`. */
export function removeDay(entries: Entry[], date: string): Entry[] {
  return entries.filter(e => e.date !== date)
}

/** What is wrong with a day and its minutes, in the form's words, or undefined. */
export function entryProblem(date: string, minutes: string): string | undefined {
  if (!isDate(date)) return 'Choose the day this takes effect.'
  const n = Number(minutes.trim())
  return minutes.trim() && Number.isFinite(n) && n >= 1 && n <= 1440 ? undefined : 'Enter the minutes between breaks, from 1 to 1440.'
}

/** The minutes between breaks on `today` (an ISO date): in a straight line by day between the entries around it, the nearest entry's value
 *  before the first and after the last, `base` with none. */
export function effectiveMinutes(base: number, entries: Entry[], today: string): number {
  const list = sorted(entries)
  const first = list[0]
  const last = list[list.length - 1]
  if (!first || !last) return base
  if (today <= first.date) return first.minutes
  if (today >= last.date) return last.minutes
  const i = list.findIndex(e => e.date >= today) // past the first entry and before the last, so there is one, and a before it
  const a = list[i - 1]!
  const b = list[i]!
  return a.minutes + ((b.minutes - a.minutes) * (day(today) - day(a.date))) / (day(b.date) - day(a.date))
}
