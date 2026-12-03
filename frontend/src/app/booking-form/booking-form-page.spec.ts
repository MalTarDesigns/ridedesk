import { HttpTestingController, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { FORM, QUOTE, aBooking } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { IntakeParse } from './booking-form-api';
import { BookingFormPage, PREVIEW_DEBOUNCE_MS } from './booking-form-page';
import { BookingNotice } from '../bookings/booking-notice';
import { QuickAddNote } from './quick-add-note';

const FORM_URL = '/v1/businesses/b-1/booking-form';
const PARSE_URL = '/v1/businesses/b-1/intake/parse';
const PREVIEW_URL = '/v1/businesses/b-1/bookings/preview';
const BOOKINGS_URL = '/v1/businesses/b-1/bookings';
const NOTE = 'Mr. Smith 555 0142, JFK pickup Fri 9pm from 1 Main St, 4 people, SUV';

/** A parse of NOTE: most fields read, the vehicle unsure, the time ambiguous. */
const PARSED: IntakeParse = {
  fields: {
    name: { value: 'Mr. Smith', confidence: 0.95 },
    phone: { value: '555 0142', confidence: 0.9 },
    pickup: { value: '1 Main St', confidence: 0.9 },
    pickup_at: { value: '2026-12-04T21:00:00-05:00', confidence: 0.85 },
    passengers: { value: 4, confidence: 0.9 },
    vehicle_class: { value: 'suv', confidence: 0.4 },
    airport: { value: 'JFK', confidence: 0.9 },
  },
  missing: [],
  unclear: ['vehicle_class', 'pickup_at'],
  fallback: false,
};

describe('BookingFormPage', () => {
  let http: HttpTestingController;
  let navigate: ReturnType<typeof vi.spyOn>;

  async function render(note?: string) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    navigate = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    if (note) TestBed.inject(QuickAddNote).set(note);
    const fixture = TestBed.createComponent(BookingFormPage);
    await fixture.whenStable();
    return fixture;
  }

  async function loadForm(fixture: ComponentFixture<BookingFormPage>) {
    http.expectOne(FORM_URL).flush(FORM);
    await fixture.whenStable();
  }

  /** Wait out the preview debounce, then return the preview request. */
  async function nextPreview(fixture: ComponentFixture<BookingFormPage>): Promise<TestRequest> {
    await new Promise((resolve) => setTimeout(resolve, PREVIEW_DEBOUNCE_MS + 50));
    await fixture.whenStable();
    return http.expectOne(PREVIEW_URL);
  }

  function field(fixture: ComponentFixture<BookingFormPage>, key: string): HTMLElement {
    return fixture.nativeElement.querySelector(`[data-field="${key}"]`);
  }

  function control(fixture: ComponentFixture<BookingFormPage>, key: string) {
    return fixture.nativeElement.querySelector(`#field-${key}`) as HTMLInputElement;
  }

  /** Type into a field and leave it, as the owner does. */
  function type(fixture: ComponentFixture<BookingFormPage>, id: string, value: string) {
    typeWithoutLeaving(fixture, id, value);
    fixture.nativeElement.querySelector(`#${id}`).dispatchEvent(new Event('blur'));
  }

  function typeWithoutLeaving(
    fixture: ComponentFixture<BookingFormPage>,
    id: string,
    value: string,
  ) {
    const input = fixture.nativeElement.querySelector(`#${id}`) as HTMLInputElement;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  async function choose(fixture: ComponentFixture<BookingFormPage>, key: string, label: string) {
    control(fixture, key).click();
    await fixture.whenStable();
    const options = Array.from(document.querySelectorAll<HTMLElement>('mat-option'));
    options.find((option) => option.textContent?.trim() === label)!.click();
    await fixture.whenStable();
  }

  async function fillIn(fixture: ComponentFixture<BookingFormPage>) {
    type(fixture, 'field-name', ' Ada Lovelace ');
    type(fixture, 'field-phone', '+1 555 0142');
    type(fixture, 'field-pickup', '350 5th Ave');
    type(fixture, 'field-pickup_at', '2026-12-05T10:00');
    type(fixture, 'field-passengers', '2');
    await choose(fixture, 'vehicle_class', 'Luxury SUV');
  }

  async function book(fixture: ComponentFixture<BookingFormPage>) {
    fixture.nativeElement.querySelector('button[type="submit"]').click();
    await fixture.whenStable();
  }

  /** The text on screen, with runs of whitespace read as one space. */
  function text(fixture: ComponentFixture<BookingFormPage>, selector?: string): string {
    const root: HTMLElement = selector
      ? fixture.nativeElement.querySelector(selector)
      : fixture.nativeElement;
    return root.textContent!.replace(/\s+/g, ' ');
  }

  afterEach(() => http.verify());

  it('draws the form from the business config, with no AI call for a manual booking', async () => {
    const fixture = await render();
    expect(text(fixture)).toContain('Loading the form');
    await loadForm(fixture);

    const labels = Array.from<HTMLElement>(fixture.nativeElement.querySelectorAll('mat-label'));
    expect(labels.map((label) => label.textContent?.trim())).toEqual([
      ...FORM.fields.map((f) => f.label),
      'Your price (optional)',
    ]);
    expect(control(fixture, 'pickup_at').type).toBe('datetime-local');
    expect(control(fixture, 'passengers').type).toBe('number');
    expect(control(fixture, 'phone').type).toBe('tel');
    expect(control(fixture, 'notes').tagName).toBe('TEXTAREA');
    expect(control(fixture, 'vehicle_class').tagName).toBe('MAT-SELECT');
    expect(text(fixture)).toContain('Add the date and time to see the quote');
    expect(fixture.nativeElement.querySelector('.note')).toBeNull();
    http.expectNone(PARSE_URL);
  });

  it('pre-fills the form from the note and marks what to check', async () => {
    const fixture = await render(NOTE);
    expect(text(fixture)).toContain('Reading your note');
    const parse = http.expectOne(PARSE_URL);
    expect(parse.request.body).toEqual({ text: NOTE });
    parse.flush({ ...PARSED, missing: ['email'] });
    await loadForm(fixture);

    expect(control(fixture, 'name').value).toBe('Mr. Smith');
    expect(control(fixture, 'passengers').value).toBe('4');
    // The business's local time, without the offset, as a datetime-local input takes it.
    expect(control(fixture, 'pickup_at').value).toBe('2026-12-04T21:00');
    expect(control(fixture, 'vehicle_class').textContent).toContain('Luxury SUV');

    // Unclear and low-confidence fields say to check them; missing ones say so.
    expect(field(fixture, 'vehicle_class').classList).toContain('check');
    expect(field(fixture, 'vehicle_class').textContent).toContain('Check this');
    expect(field(fixture, 'pickup_at').classList).toContain('check');
    expect(field(fixture, 'email').classList).toContain('missing');
    expect(field(fixture, 'email').textContent).toContain('Not in your note');
    expect(field(fixture, 'name').classList).not.toContain('check');
    expect(text(fixture, '[role="status"].summary')).toContain(
      'Filled in 7 fields from your note. Check the 3 marked before booking.',
    );
    expect(text(fixture)).toContain(NOTE);

    // The pre-filled trip is priced straight away.
    const preview = await nextPreview(fixture);
    expect(preview.request.body).toEqual({
      pickup_at: '2026-12-04T21:00',
      vehicle_class: 'suv',
      pickup: '1 Main St',
      airport: 'JFK',
    });
    preview.flush({ quote: QUOTE, missing: [], problem: null, available: true });
  });

  it('highlights a low-confidence field even when the parser does not list it', async () => {
    const fixture = await render(NOTE);
    http.expectOne(PARSE_URL).flush({ ...PARSED, unclear: [] });
    await loadForm(fixture);

    expect(field(fixture, 'vehicle_class').classList).toContain('check');
    expect(field(fixture, 'pickup_at').classList).not.toContain('check');
  });

  it.each([
    ['the AI falls back', (r: TestRequest) => r.flush({ ...PARSED, fields: {}, fallback: true })],
    ['the parse call fails', (r: TestRequest) => r.flush('', { status: 503, statusText: 'Down' })],
    ['the parser is not there', (r: TestRequest) => r.flush('', { status: 404, statusText: 'No' })],
  ])('opens the plain form with the note kept when %s', async (_, answer) => {
    const fixture = await render(NOTE);
    answer(http.expectOne(PARSE_URL));
    await loadForm(fixture);

    expect(control(fixture, 'notes').value).toBe(NOTE);
    expect(control(fixture, 'name').value).toBe('');
    expect(fixture.nativeElement.querySelector('.check, .missing')).toBeNull();
    expect(text(fixture, '.summary')).toContain('Could not read the note automatically');
    expect(text(fixture)).toContain('Your note is kept in "Notes"');
  });

  it('shows the quote and the calendar answer as the trip is filled in', async () => {
    const fixture = await render();
    await loadForm(fixture);
    await fillIn(fixture);
    await choose(fixture, 'airport', 'JFK');

    const preview = await nextPreview(fixture);
    // Only what pricing and the calendar read, with the time as typed.
    expect(preview.request.body).toEqual({
      pickup_at: '2026-12-05T10:00',
      vehicle_class: 'suv',
      pickup: '350 5th Ave',
      airport: 'JFK',
    });
    preview.flush({ quote: QUOTE, missing: [], problem: null, available: true });
    await fixture.whenStable();

    expect(text(fixture)).toContain('Free at that time.');
    expect(text(fixture)).toContain('Airport flat rate (JFK, suv)');
    expect(text(fixture)).toContain('$180.00');
  });

  it('says when the time is busy and what pricing still needs', async () => {
    const fixture = await render();
    await loadForm(fixture);
    type(fixture, 'field-pickup_at', '2026-12-05T10:00');

    (await nextPreview(fixture)).flush({
      quote: null,
      missing: ['vehicle_class', 'dropoff'],
      problem: null,
      available: false,
    });
    await fixture.whenStable();

    expect(text(fixture)).toContain('Busy at that time.');
    expect(text(fixture)).toContain('No quote yet. It needs: vehicle class, dropoff.');
  });

  it('says why the trip cannot be priced when the API says', async () => {
    const fixture = await render();
    await loadForm(fixture);
    type(fixture, 'field-pickup_at', '2026-12-05T10:00');

    (await nextPreview(fixture)).flush({
      quote: null,
      missing: ['distance'],
      problem:
        'not enough to price this trip: distance (no driving route found between those addresses)',
      available: true,
    });
    await fixture.whenStable();

    expect(text(fixture)).toContain('No quote yet. It needs: distance.');
    expect(text(fixture)).toContain('no driving route found between those addresses');
  });

  it('asks for a new price only when the owner leaves an address field', async () => {
    // Each address lookup can be a paid maps call, so typing alone does not ask.
    const fixture = await render();
    await loadForm(fixture);
    type(fixture, 'field-pickup_at', '2026-12-05T10:00');
    (await nextPreview(fixture)).flush({
      quote: null,
      missing: [],
      problem: null,
      available: true,
    });

    typeWithoutLeaving(fixture, 'field-pickup', '350 5th');
    await new Promise((resolve) => setTimeout(resolve, PREVIEW_DEBOUNCE_MS + 50));
    http.expectNone(PREVIEW_URL);

    fixture.nativeElement.querySelector('#field-pickup').dispatchEvent(new Event('blur'));
    const preview = await nextPreview(fixture);
    expect(preview.request.body).toEqual({ pickup_at: '2026-12-05T10:00', pickup: '350 5th' });
    preview.flush({ quote: null, missing: [], problem: null, available: true });
  });

  it('compares the owner price with the quote', async () => {
    const fixture = await render();
    await loadForm(fixture);
    type(fixture, 'field-pickup_at', '2026-12-05T10:00');
    (await nextPreview(fixture)).flush({
      quote: QUOTE,
      missing: [],
      problem: null,
      available: true,
    });

    type(fixture, 'owner-price', '200');
    await fixture.whenStable();
    expect(text(fixture)).toContain('$20.00 more than the quote. Your price will be charged.');

    type(fixture, 'owner-price', '179.5');
    await fixture.whenStable();
    expect(text(fixture)).toContain('$0.50 less than the quote.');
  });

  it('books a confirmed phone booking with the price and confirmation choice', async () => {
    const fixture = await render();
    await loadForm(fixture);
    await fillIn(fixture);
    type(fixture, 'owner-price', '160');
    fixture.nativeElement.querySelector('mat-checkbox input').click(); // do not send
    await fixture.whenStable();

    await book(fixture);
    const request = http.expectOne((r) => r.method === 'POST' && r.url === BOOKINGS_URL);
    expect(request.request.body).toEqual({
      source: 'phone',
      fields: {
        name: 'Ada Lovelace',
        phone: '+1 555 0142',
        pickup: '350 5th Ave',
        pickup_at: '2026-12-05T10:00',
        passengers: 2,
        vehicle_class: 'suv',
      },
      price: '160',
      send_confirmation: false,
    });
    expect(fixture.nativeElement.querySelector('button[type="submit"]').disabled).toBe(true);
    request.flush({ ...aBooking({ id: 'k-9', status: 'confirmed' }), confirmation: null });
    await fixture.whenStable();

    expect(navigate).toHaveBeenCalledWith('/bookings/k-9');
    expect(TestBed.inject(BookingNotice).for('k-9')).toBe('Booked.');
  });

  it('sends a confirmation by default and no price when none is set', async () => {
    const fixture = await render();
    await loadForm(fixture);
    await fillIn(fixture);

    await book(fixture);
    const request = http.expectOne((r) => r.method === 'POST' && r.url === BOOKINGS_URL);
    expect(request.request.body.send_confirmation).toBe(true);
    expect(request.request.body.price).toBeNull();
    request.flush({ ...aBooking(), confirmation: { sent: true, problem: null } });
    await fixture.whenStable();

    expect(TestBed.inject(BookingNotice).for('k-1')).toBe('Booked. Confirmation sent.');
  });

  it('says the booking is saved when the confirmation could not go out', async () => {
    const fixture = await render();
    await loadForm(fixture);
    await fillIn(fixture);

    await book(fixture);
    http
      .expectOne((r) => r.method === 'POST' && r.url === BOOKINGS_URL)
      .flush({
        ...aBooking(),
        confirmation: { sent: false, problem: 'the booking has no customer email' },
      });
    await fixture.whenStable();

    expect(navigate).toHaveBeenCalledWith('/bookings/k-1');
    expect(TestBed.inject(BookingNotice).for('k-1')).toBe(
      'Booked, but the confirmation was not sent: the booking has no customer email.',
    );
  });

  it('does not book until the required fields are in, and focuses the first gap', async () => {
    const fixture = await render();
    await loadForm(fixture);
    type(fixture, 'field-name', 'Ada');
    type(fixture, 'owner-price', '12.345');

    await book(fixture);

    http.expectNone(BOOKINGS_URL);
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Some details need fixing',
    );
    expect(field(fixture, 'phone').textContent).toContain('This is needed to book.');
    expect(document.activeElement).toBe(control(fixture, 'phone'));
    expect(text(fixture)).toContain('Enter an amount more than 0');
  });

  it('puts the server problems on their fields', async () => {
    const fixture = await render();
    await loadForm(fixture);
    await fillIn(fixture);

    await book(fixture);
    http
      .expectOne((r) => r.method === 'POST' && r.url === BOOKINGS_URL)
      .flush(
        {
          detail: [
            { loc: ['body', 'fields', 'pickup_at'], msg: 'choose a time in the future', type: 'v' },
          ],
        },
        { status: 422, statusText: 'Unprocessable' },
      );
    await fixture.whenStable();

    expect(field(fixture, 'pickup_at').textContent).toContain('Choose a time in the future.');
    expect(fixture.nativeElement.querySelector('button[type="submit"]').disabled).toBe(false);
  });

  it('says when the time was taken', async () => {
    const fixture = await render();
    await loadForm(fixture);
    await fillIn(fixture);

    await book(fixture);
    http
      .expectOne((r) => r.method === 'POST' && r.url === BOOKINGS_URL)
      .flush({ detail: 'That time is not available' }, { status: 409, statusText: 'Conflict' });
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'That time is not available. Choose another time.',
    );
    expect(navigate).not.toHaveBeenCalled();
  });

  it('offers to try again when the form cannot load', async () => {
    const fixture = await render();
    http.expectOne(FORM_URL).flush('', { status: 500, statusText: 'Error' });
    await fixture.whenStable();
    const alert: HTMLElement = fixture.nativeElement.querySelector('[role="alert"]');
    expect(alert.textContent).toContain('Could not load the booking form');

    alert.querySelector('button')!.click();
    await fixture.whenStable();
    await loadForm(fixture);

    expect(control(fixture, 'name')).not.toBeNull();
  });
});
