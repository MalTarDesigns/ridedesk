import { FormField, Inbox, InboxItem } from '../inbox/inbox-api';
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

export function anInbox(requests: InboxItem[] = [anInboxItem()]): Inbox {
  return { form_fields: FORM_FIELDS, requests };
}
