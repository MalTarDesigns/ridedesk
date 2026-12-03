import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { FORM, aBooking, aDriver, aPaymentSummary } from '../testing/fixtures';
import { anApproved } from '../testing/inbox-fixtures';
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
    // The driver and messages sections load their own data (their own specs).
    const own = (url: string) => url.endsWith('/drivers') || url.endsWith('/messages');
    for (const request of http.match((r) => own(r.url))) {
      if (!request.cancelled) request.flush([]);
    }
    // The booking form gives the option labels, and a request's Edit action.
    for (const request of http.match((r) => r.url.endsWith('/booking-form'))) {
      if (!request.cancelled) request.flush(FORM);
    }
    // So does the payments section (booking-payments.spec.ts).
    for (const request of http.match((r) => r.url.endsWith('/payments'))) {
      if (!request.cancelled) request.flush(aPaymentSummary());
    }
    http.verify();
  });

  it('shows the request, the itemised quote, the flags and the timeline', async () => {
    const fixture = await render();
    http.expectOne('/v1/businesses/b-1/bookings/k-1').flush(aBooking());
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/drivers').flush([]);
    http.expectOne('/v1/businesses/b-1/bookings/k-1/payments').flush(aPaymentSummary());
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
    expect(text).toContain('Unpaid');
    // Empty answers are left out.
    expect(text).not.toContain('Notes');
  });

  it('explains a booking without a quote', async () => {
    const fixture = await render();
    http.expectOne('/v1/businesses/b-1/bookings/k-1').flush(aBooking({ quote: null, flags: [] }));
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/drivers').flush([]);
    http.expectOne('/v1/businesses/b-1/bookings/k-1/payments').flush(aPaymentSummary());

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

  it('lets the owner approve a request here, then lists the confirmation it sent', async () => {
    const fixture = await render();
    http.expectOne('/v1/businesses/b-1/bookings/k-1').flush(aBooking());
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/booking-form').flush(FORM);
    const messages = '/v1/businesses/b-1/bookings/k-1/messages';
    for (const request of http.match(messages)) request.flush([]);
    await fixture.whenStable();
    expect(fixture.nativeElement.textContent).toContain('Waiting for you');
    const approve = [...fixture.nativeElement.querySelectorAll('button')].find(
      (b: HTMLButtonElement) => b.textContent?.trim() === 'Approve',
    ) as HTMLButtonElement;

    approve.click();
    http.expectOne('/v1/businesses/b-1/bookings/k-1/approve').flush(anApproved());
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('.summary').textContent).toContain('Confirmed');
    expect(fixture.nativeElement.querySelector('[role="status"]').textContent).toContain(
      'Ada Lovelace: request approved. Confirmation sent.',
    );
    expect(fixture.nativeElement.textContent).not.toContain('Waiting for you');
    // The actions are gone, so focus moves to the top of the booking.
    expect(document.activeElement).toBe(fixture.nativeElement.querySelector('h1'));
    // The messages section loads again to show the confirmation.
    expect(http.match(messages).length).toBeGreaterThan(0);
  });

  it('offers no approve or decline once a booking is confirmed', async () => {
    const fixture = await render();
    http.expectOne('/v1/businesses/b-1/bookings/k-1').flush(aBooking({ status: 'confirmed' }));
    await fixture.whenStable();

    expect(fixture.nativeElement.textContent).not.toContain('Waiting for you');
    expect(fixture.nativeElement.textContent).toContain('Messages');
  });

  it('shows a select answer by its configured label, not its stored key', async () => {
    const fixture = await render();
    const fields = { ...aBooking().fields, vehicle_class: 'suv', airport: 'JFK' };
    http
      .expectOne('/v1/businesses/b-1/bookings/k-1')
      .flush(aBooking({ status: 'confirmed', fields }));
    http.expectOne('/v1/businesses/b-1/booking-form').flush(FORM);
    await fixture.whenStable();
    const values = [...fixture.nativeElement.querySelectorAll('dd')].map((dd: Element) =>
      dd.textContent!.trim(),
    );

    expect(values).toContain('Luxury SUV');
    expect(values).not.toContain('suv');
    // An option with no configured label reads as its key.
    expect(values).toContain('JFK');
  });
});
