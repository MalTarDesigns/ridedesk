/** Month arithmetic for the calendar. Months are 0-based, like Date. */
export interface Month {
  year: number;
  month: number;
}

export interface DayCell {
  /** YYYY-MM-DD, the same key `localDateKey` gives a booking. */
  key: string;
  day: number;
}

const DAY_MS = 24 * 60 * 60 * 1000;

export function monthOf(dateKey: string): Month {
  const [year, month] = dateKey.split('-').map(Number);
  return { year, month: month - 1 };
}

export function addMonths({ year, month }: Month, delta: number): Month {
  const date = new Date(Date.UTC(year, month + delta, 1));
  return { year: date.getUTCFullYear(), month: date.getUTCMonth() };
}

export function dateKey(year: number, month: number, day: number): string {
  return new Date(Date.UTC(year, month, day)).toISOString().slice(0, 10);
}

/** The month's days, after `leading` empty cells so day 1 sits under its weekday (Sunday first). */
export function monthGrid({ year, month }: Month): { leading: number; days: DayCell[] } {
  const leading = new Date(Date.UTC(year, month, 1)).getUTCDay();
  const count = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  const days = Array.from({ length: count }, (_, i) => ({
    key: dateKey(year, month, i + 1),
    day: i + 1,
  }));
  return { leading, days };
}

/**
 * Instants that surely cover the whole month in any timezone: a day either
 * side of the UTC month. Bookings are then placed on days by their local date,
 * so the extra edges never show.
 */
export function monthRange({ year, month }: Month): { start: Date; end: Date } {
  return {
    start: new Date(Date.UTC(year, month, 1) - DAY_MS),
    end: new Date(Date.UTC(year, month + 1, 1) + DAY_MS),
  };
}

export function monthTitle({ year, month }: Month): string {
  return new Intl.DateTimeFormat('en-US', {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(Date.UTC(year, month, 1)));
}

export function dayTitle(key: string): string {
  return new Intl.DateTimeFormat('en-US', {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(`${key}T00:00:00Z`));
}
