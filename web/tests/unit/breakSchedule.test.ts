import { describe, expect, it } from 'vitest'
import { effectiveMinutes, entryProblem, formatSchedule, isDate, parseSchedule, removeDay, setDay } from '../../src/breakSchedule'

describe('the break schedule', () => {
  it('keeps one entry a day, in date order, a new one overriding the old', () => {
    let e = setDay([], '2026-12-20', 10)
    e = setDay(e, '2026-12-10', 30)
    e = setDay(e, '2026-12-20', 12)
    expect(e).toEqual([{ date: '2026-12-10', minutes: 30 }, { date: '2026-12-20', minutes: 12 }])
    expect(formatSchedule(e)).toBe('2026-12-10=30,2026-12-20=12')
    expect(removeDay(e, '2026-12-10')).toEqual([{ date: '2026-12-20', minutes: 12 }])
  })

  it('reads the setting text, dropping what the server would refuse and doubled days', () => {
    expect(parseSchedule('')).toEqual([])
    expect(parseSchedule('2026-12-20=10, 2026-12-10=30.5,bad,2026-02-30=5,2026-12-20=12')).toEqual([
      { date: '2026-12-10', minutes: 30.5 },
      { date: '2026-12-20', minutes: 12 },
    ])
  })

  it('checks days and minutes', () => {
    expect(isDate('2026-12-31')).toBe(true)
    expect(isDate('2026-02-30')).toBe(false)
    expect(isDate('')).toBe(false)
    expect(entryProblem('', '5')).toMatch(/Choose the day/)
    expect(entryProblem('2026-12-10', '0')).toMatch(/from 1 to 1440/)
    expect(entryProblem('2026-12-10', ' ')).toBeDefined()
    expect(entryProblem('2026-12-10', '15')).toBeUndefined()
  })

  it('moves in a straight line by day, and holds the nearest value outside', () => {
    const e = parseSchedule('2026-12-10=30,2026-12-20=10,2026-12-30=20')
    expect(effectiveMinutes(5, [], '2026-12-15')).toBe(5)
    expect(effectiveMinutes(5, e, '2026-01-01')).toBe(30)
    expect(effectiveMinutes(5, e, '2027-01-01')).toBe(20)
    expect(effectiveMinutes(5, e, '2026-12-15')).toBe(20)
    expect(effectiveMinutes(5, e, '2026-12-12')).toBeCloseTo(26)
    expect(effectiveMinutes(5, e, '2026-12-25')).toBe(15)
    expect(effectiveMinutes(5, e, '2026-12-20')).toBe(10)
  })
})
