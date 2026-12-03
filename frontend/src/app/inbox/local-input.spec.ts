import { localInputValue } from './local-input';

describe('localInputValue', () => {
  it('shows an instant as the business’s local time', () => {
    expect(localInputValue('2026-12-05T15:00:00Z', 'America/New_York')).toBe('2026-12-05T10:00');
  });

  it('uses the business’s date, not UTC’s, near midnight', () => {
    expect(localInputValue('2026-12-06T03:30:00Z', 'America/New_York')).toBe('2026-12-05T22:30');
  });

  it('writes midnight as 00, not 24', () => {
    expect(localInputValue('2026-07-01T04:00:00Z', 'America/New_York')).toBe('2026-07-01T00:00');
  });
});
