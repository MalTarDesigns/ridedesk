import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { aBooking } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { BOOKINGS_LIMIT } from './bookings-api';
import { BookingsCalendar } from './bookings-calendar';

describe('BookingsCalendar', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    // Noon in New York on 3 December 2026.
    vi.useFakeTimers({ now: new Date('2026-12-03T17:00:00Z'), toFake: ['Date'] });
  });

  afterEach(() => {
    vi.useRealTimers();
    http.verify();
  });

  async function render() {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(BookingsCalendar);
    await fixture.whenStable();
    return fixture;
  }

  const listUrl = (r: { url: string }) => r.url === '/v1/businesses/b-1/bookings';
  const day = (el: HTMLElement, label: string) =>
    el.querySelector<HTMLButtonElement>(`button[aria-label^="${label}"]`)!;

  it('loads the month and marks the days that have bookings', async () => {
    const fixture = await render();
    const el: HTMLElement = fixture.nativeElement;
    const request = http.expectOne(listUrl);
    expect(request.request.params.get('start')).toBe('2026-11-30T00:00:00.000Z');
    expect(request.request.params.get('end')).toBe('2027-01-02T00:00:00.000Z');
    // 23:30 on the 5th in New York, which is the 6th in UTC.
    request.flush([aBooking({ pickup_at: '2026-12-06T04:30:00Z' })]);
    await fixture.whenStable();

    expect(el.querySelector('h1')!.textContent).toContain('December 2026');
    expect(day(el, 'Saturday, December 5').getAttribute('aria-label')).toContain('1 booking');
    expect(day(el, 'Sunday, December 6').getAttribute('aria-label')).toContain('no bookings');
    expect(day(el, 'Thursday, December 3').getAttribute('aria-current')).toBe('date');
  });

  it('shows the chosen day’s bookings', async () => {
    const fixture = await render();
    const el: HTMLElement = fixture.nativeElement;
    http.expectOne(listUrl).flush([aBooking()]);
    await fixture.whenStable();

    expect(el.textContent).toContain('No bookings on this day.');

    day(el, 'Saturday, December 5').click();
    await fixture.whenStable();

    expect(day(el, 'Saturday, December 5').getAttribute('aria-pressed')).toBe('true');
    expect(el.querySelector('h2')!.textContent).toContain('Saturday, December 5');
    expect(el.querySelector('app-booking-card')!.textContent).toContain('10:00 AM');
  });

  it('says when the month has more bookings than were loaded', async () => {
    const fixture = await render();
    const full = Array.from({ length: BOOKINGS_LIMIT }, (_, i) => aBooking({ id: `k-${i}` }));
    http.expectOne(listUrl).flush(full);
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="status"]').textContent).toContain(
      `Showing the first ${BOOKINGS_LIMIT} bookings this month.`,
    );
  });

  it('loads the next month when paging forward', async () => {
    const fixture = await render();
    const el: HTMLElement = fixture.nativeElement;
    http.expectOne(listUrl).flush([]);
    await fixture.whenStable();

    el.querySelector<HTMLButtonElement>('button[aria-label="Next month"]')!.click();
    await fixture.whenStable();

    const request = http.expectOne(listUrl);
    expect(request.request.params.get('start')).toBe('2026-12-31T00:00:00.000Z');
    request.flush([]);
    await fixture.whenStable();
    expect(el.querySelector('h1')!.textContent).toContain('January 2027');
    expect(el.querySelector('h2')!.textContent).toContain('Friday, January 1');
  });
});
