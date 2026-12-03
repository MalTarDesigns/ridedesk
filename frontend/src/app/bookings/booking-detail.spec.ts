import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { aBooking, aDriver } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { BookingDetail } from './booking-detail';
import { BookingNotice } from './booking-notice';

describe('BookingDetail', () => {
  let http: HttpTestingController;

  async function render(id = 'k-1', notice?: [string, string]) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    if (notice) TestBed.inject(BookingNotice).set(...notice);
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(BookingDetail);
    fixture.componentRef.setInput('id', id);
    await fixture.whenStable();
    return fixture;
  }

  afterEach(() => {
    // The driver section loads its own drivers and messages (driver-assignment.spec.ts).
    const own = (url: string) => url.endsWith('/drivers') || url.endsWith('/messages');
    for (const request of http.match((r) => own(r.url))) {
      if (!request.cancelled) request.flush([]);
    }
    http.verify();
  });

  it('shows the request, the itemised quote, the flags and the timeline', async () => {
    const fixture = await render();
    http.expectOne('/v1/businesses/b-1/bookings/k-1').flush(aBooking());
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/drivers').flush([]);
    await fixture.whenStable();
    const text: string = fixture.nativeElement.textContent;

    expect(fixture.nativeElement.querySelector('h1').textContent).toContain('Ada Lovelace');
    expect(text).toContain('Airport flat rate');
    expect(text).toContain('$150.00');
    expect(text).toContain('$180.00');
    expect(text).toContain('8 passengers (flagged at 7 or more)');
    expect(text).toContain('350 5th Ave');
    expect(text).toContain('Not assigned yet.');
    expect(text).toContain('Thu, Dec 3, 8:00 AM');
    // Empty answers are left out.
    expect(text).not.toContain('Notes');
  });

  it('explains a booking without a quote', async () => {
    const fixture = await render();
    http.expectOne('/v1/businesses/b-1/bookings/k-1').flush(aBooking({ quote: null, flags: [] }));
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/drivers').flush([]);

    expect(fixture.nativeElement.textContent).toContain('No quote yet');
    expect(fixture.nativeElement.textContent).not.toContain('Needs a look');
  });

  it('shows the owner price on a phone booking next to the quote', async () => {
    const fixture = await render();
    http
      .expectOne('/v1/businesses/b-1/bookings/k-1')
      .flush(aBooking({ source: 'phone', status: 'confirmed', owner_price: '200.00' }));
    await fixture.whenStable();
    const text: string = fixture.nativeElement.textContent;

    expect(text).toContain('Confirmed');
    expect(text).toContain('$180.00');
    expect(fixture.nativeElement.querySelector('.owner-price').textContent).toContain(
      'Your price$200.00',
    );
  });

  it('shows the owner price in the business currency, with or without a quote', async () => {
    const fixture = await render();
    http
      .expectOne('/v1/businesses/b-1/bookings/k-1')
      .flush(aBooking({ quote: null, currency: 'CAD', owner_price: '200.00' }));
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('.owner-price').textContent).toContain('CA$200.00');
  });

  it('announces the line from the booking form in a live region that was there first', async () => {
    const fixture = await render('k-1', ['k-1', 'Booked. Confirmation sent.']);
    // Present and empty while loading, so screen readers hear it when it fills.
    const region: HTMLElement = fixture.nativeElement.querySelector('[role="status"]');
    expect(region.textContent!.trim()).toBe('');

    http.expectOne('/v1/businesses/b-1/bookings/k-1').flush(aBooking());
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="status"]')).toBe(region);
    expect(region.textContent).toContain('Booked. Confirmation sent.');
    fixture.destroy();
    expect(TestBed.inject(BookingNotice).for('k-1')).toBeNull();
  });

  it('shows no line meant for another booking', async () => {
    const fixture = await render('k-1', ['k-2', 'Booked.']);
    http.expectOne('/v1/businesses/b-1/bookings/k-1').flush(aBooking());
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="status"]').textContent.trim()).toBe('');
  });

  it('says so when the booking cannot be loaded', async () => {
    const fixture = await render('missing');
    http
      .expectOne('/v1/businesses/b-1/bookings/missing')
      .flush(null, { status: 404, statusText: 'Not Found' });
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'could not be loaded',
    );
  });

  it('warns about a ride that needs a driver, and drops the warning once one is assigned', async () => {
    const fixture = await render();
    http.expectOne('/v1/businesses/b-1/bookings/k-1').flush(aBooking({ needs_driver: true }));
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/drivers').flush([aDriver()]);
    await fixture.whenStable();
    const summary = () => fixture.nativeElement.querySelector('.summary').textContent;
    expect(summary()).toContain('Needs a driver');

    fixture.nativeElement.querySelector('mat-button-toggle button').click();
    http
      .expectOne('/v1/businesses/b-1/bookings/k-1/driver')
      .flush(aBooking({ driver_id: 'd-1', needs_driver: false }));
    await fixture.whenStable();

    expect(summary()).not.toContain('Needs a driver');
  });
});
