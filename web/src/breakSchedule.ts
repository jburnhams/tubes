// The break schedule, as the form edits it: the same `YYYY-MM-DD=minutes` text the server keeps in the setting break_schedule and reads in
// src/tubes/breaks.py, whose rules these functions repeat for the form (the server alone decides what a break really waits: GET /api/break).
// A day is a `Row`: its minutes stay the text that was typed (so "1." on the way to "1.5" is not mangled) and are checked by `scheduleProblem`
// before saving. Dates stay ISO strings, which sort as text, so no time zone enters into it; days are counted from UTC midnights for the same reason.

export type Row = { date: string; minutes: string }

const DAY = 86_400_000
const day = (iso: string) => Date.parse(`${iso}T00:00:00Z`) / DAY

/** Whether `iso` is a real calendar date written `YYYY-MM-DD` (2026-02-30 and 2026-13-01 are not). */
export function isDate(iso: string): boolean {
  const t = Date.parse(`${iso}T00:00:00Z`)
  return /^\d{4}-\d{2}-\d{2}$/.test(iso) && !Number.isNaN(t) && new Date(t).toISOString().startsWith(iso)
}

/** What is wrong with a day, or with minutes, in the form's words, or undefined. */
export function dayProblem(date: string): string | undefined {
  return isDate(date) ? undefined : 'Choose the day this takes effect.'
}
export function minutesProblem(minutes: string): string | undefined {
  const n = Number(minutes.trim())
  return minutes.trim() && Number.isFinite(n) && n >= 1 && n <= 1440 ? undefined : 'Enter the minutes between breaks, from 1 to 1440.'
}

const sorted = (rows: Row[]) => [...rows].sort((a, b) => a.date.localeCompare(b.date))

/** The rows with `date` set to `minutes`: a day already there is overridden, never doubled, and the list stays in date order. */
export function setDay(rows: Row[], date: string, minutes: string): Row[] {
  return sorted([...rows.filter(r => r.date !== date), { date, minutes }])
}

/** The rows without `date`. */
export function removeDay(rows: Row[], date: string): Row[] {
  return rows.filter(r => r.date !== date)
}

/** The rows of the setting's text; anything the server would not have saved is left out. */
export function parseSchedule(text: string): Row[] {
  let rows: Row[] = []
  for (const item of text.split(',')) {
    const [date = '', minutes = '', ...extra] = item.trim().split('=')
    if (!extra.length && !dayProblem(date.trim()) && !minutesProblem(minutes)) rows = setDay(rows, date.trim(), String(Number(minutes)))
  }
  return rows
}

/** The text to save: sorted by date, one entry a day, the minutes as numbers. */
export function formatSchedule(rows: Row[]): string {
  return sorted(rows).map(r => `${r.date}=${Number(r.minutes)}`).join(',')
}

/** The first problem among the rows, or undefined: what stops a save. */
export function scheduleProblem(rows: Row[]): string | undefined {
  return rows.map(r => dayProblem(r.date) ?? minutesProblem(r.minutes)).find(Boolean)
}

/** The minutes between breaks on `today` (an ISO date): in a straight line by day between the rows around it, the nearest row's value
 *  before the first and after the last, `base` with none. Rows whose minutes are not yet a valid number are left out. */
export function effectiveMinutes(base: number, rows: Row[], today: string): number {
  const list = sorted(rows.filter(r => !minutesProblem(r.minutes))).map(r => ({ date: r.date, minutes: Number(r.minutes) }))
  const first = list[0]
  const last = list[list.length - 1]
  if (!first || !last) return base
  if (today <= first.date) return first.minutes
  if (today >= last.date) return last.minutes
  const i = list.findIndex(e => e.date >= today) // past the first entry and before the last, so there is one, and one before it
  const a = list[i - 1]!
  const b = list[i]!
  return a.minutes + ((b.minutes - a.minutes) * (day(today) - day(a.date))) / (day(b.date) - day(a.date))
}
