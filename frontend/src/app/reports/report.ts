import { BookingSource } from '../bookings/booking';

/** The weekly report the API returns (`WeeklyReport` in backend/ridedesk/reports.py). */
export interface WeeklyReport {
  /** ISO week, for example 2026-W49, in the business timezone. */
  week: string;
  previous_week: string;
  next_week: string;
  /** Monday and Sunday, YYYY-MM-DD. */
  starts_on: string;
  ends_on: string;
  timezone: string;
  currency: string;
  /** The sections the business's config asks for. */
  metrics: string[];
  bookings: { total: number; by_source: { source: BookingSource; bookings: number }[] };
  // Decimals arrive as strings, so money is never rounded through a float.
  revenue: { estimated: string; unpriced_bookings: number };
  collected: {
    total: string;
    /** `amount` is payments less refunds; `refunded` is the refunds, positive. */
    by_method: { method: string; name: string; amount: string; refunded: string }[];
  };
  by_trip_type: { key: string | null; label: string; bookings: number }[];
  /** All seven days, Monday first. */
  by_day: { date: string; bookings: number }[];
  response_time: { average_seconds: number | null; answered: number; unanswered: number };
  rides_per_driver: { driver_id: string | null; name: string | null; rides: number }[];
}

export interface ReportSummary {
  week: string;
  /** Null when no summary could be written. */
  summary: string | null;
  fallback: boolean;
}

/** A wait as the owner would say it: "20 min", "1 h 5 min". */
export function formatDuration(seconds: number): string {
  if (seconds < 60) return 'Under a minute';
  const minutes = Math.round(seconds / 60);
  const hours = Math.floor(minutes / 60);
  if (!hours) return `${minutes} min`;
  return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
}

/** A calendar date (YYYY-MM-DD) as written, with no timezone shift. */
export function formatDay(date: string, options: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat('en-US', { ...options, timeZone: 'UTC' }).format(
    new Date(`${date}T00:00:00Z`),
  );
}
