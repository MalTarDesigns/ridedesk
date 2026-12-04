import { addMonths, dayTitle, monthGrid, monthOf, monthRange, monthTitle } from './calendar-month';

describe('calendar month helpers', () => {
  it('places day 1 under its weekday', () => {
    // 1 December 2026 is a Tuesday: two empty cells (Sunday, Monday) first.
    const grid = monthGrid({ year: 2026, month: 11 });

    expect(grid.leading).toBe(2);
    expect(grid.days).toHaveLength(31);
    expect(grid.days[0]).toEqual({ key: '2026-12-01', day: 1 });
    expect(grid.days[30].key).toBe('2026-12-31');
  });

  it('knows February in a leap year', () => {
    expect(monthGrid({ year: 2028, month: 1 }).days).toHaveLength(29);
  });

  it('pages across the year boundary', () => {
    expect(addMonths({ year: 2026, month: 11 }, 1)).toEqual({ year: 2027, month: 0 });
    expect(addMonths({ year: 2027, month: 0 }, -1)).toEqual({ year: 2026, month: 11 });
  });

  it('reads the month from a date key', () => {
    expect(monthOf('2026-12-05')).toEqual({ year: 2026, month: 11 });
  });

  it('asks for a day either side of the month, to cover every timezone', () => {
    const range = monthRange({ year: 2026, month: 11 });

    expect(range.start.toISOString()).toBe('2026-11-30T00:00:00.000Z');
    expect(range.end.toISOString()).toBe('2027-01-02T00:00:00.000Z');
  });

  it('names months and days', () => {
    expect(monthTitle({ year: 2026, month: 11 })).toBe('December 2026');
    expect(dayTitle('2026-12-05')).toBe('Saturday, December 5');
  });
});
