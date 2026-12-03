/** The booking shape the API returns (`BookingOut` in backend/ridedesk/api/v1/bookings.py). */
export type BookingStatus = 'requested' | 'confirmed' | 'declined' | 'cancelled';
export type BookingSource = 'online' | 'phone';

export interface QuoteLine {
  rule: string;
  label: string;
  // Decimals arrive as strings, so money is never rounded through a float.
  amount: string;
}

export interface Quote {
  currency: string;
  lines: QuoteLine[];
  total: string;
}

export interface BookingFlag {
  key: string;
  reason: string;
}

export type FieldValue = string | number | boolean | null;

export interface Booking {
  id: string;
  business_id: string;
  source: BookingSource;
  status: BookingStatus;
  pickup_at: string;
  fields: Record<string, FieldValue>;
  quote: Quote | null;
  /** The business's currency, for the owner's price when there is no quote. */
  currency: string;
  /** The owner's own price on a phone booking. It wins over the quote's total. */
  owner_price: string | null;
  send_confirmation: boolean;
  flags: BookingFlag[];
  driver_id: string | null;
  /** A live ride with no driver, inside the business's warning window (worked out by the API). */
  needs_driver: boolean;
  created_at: string;
  first_response_at: string | null;
  approved_at: string | null;
}

/** The create response: a booking, plus what happened to the confirmation he asked for. */
export interface BookingCreated extends Booking {
  confirmation: { sent: boolean; problem: string | null } | null;
}

/** What a screen shows: one value, so it can never be loading and failed at once. */
export type ViewState<T> =
  { status: 'loading' } | { status: 'error'; message: string } | { status: 'done'; value: T };

export const STATUS_LABELS: Record<BookingStatus, string> = {
  requested: 'Requested',
  confirmed: 'Confirmed',
  declined: 'Declined',
  cancelled: 'Cancelled',
};

export const SOURCE_LABELS: Record<BookingSource, string> = {
  online: 'Online',
  phone: 'Phone',
};

/**
 * A readable label for a field or flag key, for example `pickup_at` to "Pickup at".
 * The business's own labels come with the settings API (S-9).
 */
export function readableKey(key: string): string {
  const words = key.replaceAll('_', ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function customerName(booking: Booking): string {
  const name = booking.fields['name'];
  return typeof name === 'string' && name.trim() ? name : 'No name given';
}

export function pickupPlace(booking: Booking): string | null {
  const pickup = booking.fields['pickup'];
  return typeof pickup === 'string' && pickup.trim() ? pickup : null;
}

export function formatMoney(amount: string, currency: string): string {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(Number(amount));
}

/** A date and time in the business's timezone, whatever the phone's own timezone is. */
export function formatDateTime(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat('en-US', {
    timeZone,
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(iso));
}

export function formatTime(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat('en-US', { timeZone, hour: 'numeric', minute: '2-digit' }).format(
    new Date(iso),
  );
}

/** The calendar day (YYYY-MM-DD) an instant falls on in the business's timezone. */
export function localDateKey(iso: string, timeZone: string): string {
  // en-CA formats dates as YYYY-MM-DD.
  return new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date(iso));
}

/** One email or SMS sent about a booking (`MessageOut` in backend/ridedesk/api/v1/messages.py). */
export interface BookingMessage {
  id: string;
  channel: 'email' | 'sms';
  recipient: string;
  recipient_kind: 'customer' | 'driver';
  /** The template key, for example `confirmation` or `driver_assignment`. */
  type: string;
  /** `pending` and `skipped` are reminders: waiting for the owner, or not sent on purpose. */
  status: 'pending' | 'sent' | 'failed' | 'skipped';
  sent_at: string | null;
  created_at: string;
}
