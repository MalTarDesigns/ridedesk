import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { aBooking } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { BOOKINGS_LIMIT } from './bookings-api';
import { BookingsList } from './bookings-list';

describe('BookingsList', () => {
  let http: HttpTestingController;

  async function render() {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(BookingsList);
    await fixture.whenStable();
    return fixture;
  }

  const listUrl = (r: { url: string }) => r.url === '/v1/businesses/b-1/bookings';

  afterEach(() => http.verify());

  it('asks for upcoming bookings and shows each one', async () => {
    const fixture = await render();
    const request = http.expectOne(listUrl);
    expect(request.request.params.has('start')).toBe(true);
    request.flush([
      aBooking(),
      aBooking({ id: 'k-2', fields: { name: 'Grace Hopper' }, quote: null }),
    ]);
    await fixture.whenStable();

    const cards = fixture.nativeElement.querySelectorAll('app-booking-card a');
    expect(cards).toHaveLength(2);
    expect(cards[0].textContent).toContain('Ada Lovelace');
    expect(cards[0].textContent).toContain('Sat, Dec 5, 10:00 AM');
    expect(cards[0].textContent).toContain('$180.00');
    expect(cards[0].textContent).toContain('Large group');
    expect(cards[0].getAttribute('href')).toBe('/bookings/k-1');
    expect(cards[1].textContent).toContain('No quote');
  });

  it('says when only the first bookings are shown', async () => {
    const fixture = await render();
    const full = Array.from({ length: BOOKINGS_LIMIT }, (_, i) => aBooking({ id: `k-${i}` }));
    http.expectOne(listUrl).flush(full);
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="status"]').textContent).toContain(
      `Showing the first ${BOOKINGS_LIMIT} bookings.`,
    );
  });

  it('shows no such notice below the limit', async () => {
    const fixture = await render();
    http.expectOne(listUrl).flush([aBooking()]);
    await fixture.whenStable();

    expect(fixture.nativeElement.textContent).not.toContain('Showing the first');
  });

  it('says when there are no bookings', async () => {
    const fixture = await render();
    http.expectOne(listUrl).flush([]);
    await fixture.whenStable();

    expect(fixture.nativeElement.textContent).toContain('No upcoming bookings yet');
  });

  it('shows an error with a way to try again', async () => {
    const fixture = await render();
    http.expectOne(listUrl).flush(null, { status: 500, statusText: 'Error' });
    await fixture.whenStable();

    const alert: HTMLElement = fixture.nativeElement.querySelector('[role="alert"]');
    expect(alert.textContent).toContain('Could not load bookings');

    alert.querySelector('button')!.click();
    await fixture.whenStable();
    http.expectOne(listUrl).flush([aBooking()]);
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="alert"]')).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Ada Lovelace');
  });
});
