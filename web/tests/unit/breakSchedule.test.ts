import { describe, expect, it } from 'vitest'
import { dayProblem, effectiveMinutes, formatSchedule, isDate, minutesProblem, parseSchedule, removeDay, scheduleProblem, setDay } from '../../src/breakSchedule'

const row = (date: string, minutes: string) => ({ date, minutes })

describe('the break schedule', () => {
  it('keeps one entry a day, in date order, a new one overriding the old', () => {
    let e = setDay([], '2026-12-20', '10')
    e = setDay(e, '2026-12-10', '30')
    e = setDay(e, '2026-12-20', '12')
    expect(e).toEqual([row('2026-12-10', '30'), row('2026-12-20', '12')])
    expect(formatSchedule(e)).toBe('2026-12-10=30,2026-12-20=12')
    expect(removeDay(e, '2026-12-10')).toEqual([row('2026-12-20', '12')])
  })

  it('reads the setting text, dropping what the server would refuse and doubled days', () => {
    expect(parseSchedule('')).toEqual([])
    expect(parseSchedule('2026-12-20=10, 2026-12-10=30.5,bad,2026-02-30=5,2026-13-01=5,2026-12-11=0,2026-12-12=2000,2026-12-13=5=6,2026-12-20=12')).toEqual([
      row('2026-12-10', '30.5'),
      row('2026-12-20', '12'),
    ])
  })

  it('checks that a day is a real date', () => {
    expect(isDate('2026-12-31')).toBe(true)
    expect(isDate('2026-02-30')).toBe(false)
    expect(isDate('2026-13-01')).toBe(false)
    expect(isDate('')).toBe(false)
    expect(dayProblem('')).toMatch(/Choose the day/)
    expect(dayProblem('2026-12-10')).toBeUndefined()
  })

  it('checks the minutes', () => {
    expect(minutesProblem('0')).toMatch(/from 1 to 1440/)
    expect(minutesProblem(' ')).toBeDefined()
    expect(minutesProblem('1441')).toBeDefined()
    expect(minutesProblem('15')).toBeUndefined()
  })

  it('holds what is typed on the way to a number', () => {
    expect(setDay([], '2026-12-10', '1.')).toEqual([row('2026-12-10', '1.')])
  })

  it('names the first problem among the rows', () => {
    expect(scheduleProblem([row('2026-12-10', '15'), row('2026-12-11', '0')])).toMatch(/from 1 to 1440/)
    expect(scheduleProblem([row('2026-12-10', '15')])).toBeUndefined()
    expect(scheduleProblem([row('', '15')])).toMatch(/Choose the day/)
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
    expect(effectiveMinutes(5, [row('2026-12-10', '')], '2026-12-10')).toBe(5) // half typed: not counted
  })
})
