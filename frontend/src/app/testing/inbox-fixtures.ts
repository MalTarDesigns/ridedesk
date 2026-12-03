import { FormField } from '../booking-form/booking-form-api';
import { Booking } from '../bookings/booking';
import { ApprovedBooking, InboxItem } from '../inbox/inbox-api';
import { aBooking } from './fixtures';

export const FORM_FIELDS: FormField[] = [
  { key: 'name', label: 'Your name', type: 'text', required: true, options: [] },
  { key: 'pickup', label: 'Pickup address', type: 'address', required: true, options: [] },
  { key: 'pickup_at', label: 'Date and time', type: 'datetime', required: true, options: [] },
  { key: 'passengers', label: 'Passengers', type: 'number', required: true, options: [] },
  {
    key: 'vehicle_class',
    label: 'Vehicle',
    type: 'select',
    required: false,
    options: ['sedan', 'suv'],
  },
  { key: 'notes', label: 'Anything else', type: 'textarea', required: false, options: [] },
];

export function anInboxItem(overrides: Partial<InboxItem> = {}): InboxItem {
  return {
    ...aBooking(),
    confirmation: {
      subject: 'Your ride on Sat, Dec 5 at 10:00 AM is confirmed',
      body: 'Hi Ada Lovelace, your SUV is booked. Estimated total: USD 180.00.',
    },
    ai_suggestion: null,
    ...overrides,
  };
}

/** The approve response, with the confirmation sent unless told otherwise. */
export function anApproved(
  overrides: Partial<Booking> = {},
  confirmation: ApprovedBooking['confirmation'] = { sent: true, problem: null },
): ApprovedBooking {
  return {
    ...aBooking({ status: 'confirmed', approved_at: '2026-12-03T14:00:00Z', ...overrides }),
    confirmation,
  };
}
