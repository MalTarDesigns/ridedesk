import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { aBooking } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { BOOKINGS_LIMIT } from './bookings-api';
import { BookingsList } from './bookings-list';

describe('BookingsList', () => {
  let http: HttpTestingController;

  async function render(unassigned?: string) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(BookingsList);
    if (unassigned) fixture.componentRef.setInput('unassigned', unassigned);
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

  it('shows a warning badge only on rides the API says need a driver', async () => {
    const fixture = await render();
    http
      .expectOne(listUrl)
      .flush([aBooking({ needs_driver: true }), aBooking({ id: 'k-2', needs_driver: false })]);
    await fixture.whenStable();

    const cards = fixture.nativeElement.querySelectorAll('app-booking-card a');
    expect(cards[0].textContent).toContain('Needs a driver');
    expect(cards[1].textContent).not.toContain('Needs a driver');
  });

  it('asks for unassigned rides only when the URL says so', async () => {
    const fixture = await render('true');
    const request = http.expectOne(listUrl);
    expect(request.request.params.get('unassigned')).toBe('true');
    request.flush([]);
    await fixture.whenStable();

    const checked = fixture.nativeElement.querySelector(
      'mat-button-toggle button[aria-checked="true"]',
    );
    expect(checked.textContent.trim()).toBe('Unassigned');
    // Not color alone: the chosen toggle also carries a check mark.
    expect(checked.querySelector('.mat-pseudo-checkbox')).not.toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Every upcoming ride has a driver.');
  });

  it('navigates to ?unassigned=true when Unassigned is chosen', async () => {
    const fixture = await render();
    expect(http.expectOne(listUrl).request.params.has('unassigned')).toBe(false);
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);

    const [, unassigned] = fixture.nativeElement.querySelectorAll('mat-button-toggle button');
    unassigned.click();

    expect(navigate).toHaveBeenCalledWith(
      [],
      expect.objectContaining({ queryParams: { unassigned: 'true' }, replaceUrl: true }),
    );
  });
});
