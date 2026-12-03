import { aBooking } from '../testing/fixtures';
import { customerName, formatDateTime, formatMoney, localDateKey, readableKey } from './booking';

describe('booking helpers', () => {
  it('puts a late-evening ride on the business’s day, not the UTC day', () => {
    // 23:30 in New York on 5 December is already 6 December in UTC.
    expect(localDateKey('2026-12-06T04:30:00Z', 'America/New_York')).toBe('2026-12-05');
    expect(localDateKey('2026-12-06T04:30:00Z', 'UTC')).toBe('2026-12-06');
  });

  it('shows times in the business’s timezone', () => {
    expect(formatDateTime('2026-12-05T15:00:00Z', 'America/New_York')).toBe('Sat, Dec 5, 10:00 AM');
  });

  it('formats money from the API’s decimal strings', () => {
    expect(formatMoney('180.00', 'USD')).toBe('$180.00');
  });

  it('turns keys into labels', () => {
    expect(readableKey('large_group')).toBe('Large group');
    expect(readableKey('pickup_at')).toBe('Pickup at');
  });

  it('says so when the customer left no name', () => {
    expect(customerName(aBooking({ fields: { name: '  ' } }))).toBe('No name given');
  });
});
