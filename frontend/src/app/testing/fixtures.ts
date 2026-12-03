import { Booking } from '../bookings/booking';
import { Owner } from '../core/auth.service';

export const OWNER: Owner = {
  email: 'owner@example.com',
  business_id: 'b-1',
  business_name: 'Demo Rides',
  timezone: 'America/New_York',
};

export function aBooking(overrides: Partial<Booking> = {}): Booking {
  return {
    id: 'k-1',
    business_id: OWNER.business_id,
    source: 'online',
    status: 'requested',
    // 10:00 in New York
    pickup_at: '2026-12-05T15:00:00Z',
    fields: { name: 'Ada Lovelace', pickup: '350 5th Ave', passengers: 8, notes: null },
    quote: {
      currency: 'USD',
      lines: [
        { rule: 'airport_flat_rate', label: 'Airport flat rate', amount: '150.00' },
        { rule: 'gratuity', label: 'Gratuity (20%)', amount: '30.00' },
      ],
      total: '180.00',
    },
    flags: [{ key: 'large_group', reason: '8 passengers (flagged at 7 or more)' }],
    driver_id: null,
    created_at: '2026-12-03T13:00:00Z',
    first_response_at: null,
    approved_at: null,
    ...overrides,
  };
}
