import { ComponentFixture, TestBed } from '@angular/core/testing';
import { BookingWidget, QUOTE_DELAY_MS, SCRIPT_ORIGIN } from './booking-widget';
import { ApiError, PublicConfig, Quote, WidgetApi } from './widget-api';

const CONFIG: PublicConfig = {
  name: 'Example Car Service',
  branding: {
    logo_url: null,
    primary_color: '#0a2342',
    accent_color: '#c9a227',
    font_family: 'Georgia, serif',
  },
  form_fields: [
    { key: 'name', label: 'Your name', type: 'text', required: true, options: [] },
    { key: 'email', label: 'Email', type: 'email', required: true, options: [] },
    { key: 'pickup', label: 'Pickup address', type: 'address', required: true, options: [] },
    { key: 'dropoff', label: 'Drop-off', type: 'address', required: false, options: [] },
    { key: 'pickup_at', label: 'Date and time', type: 'datetime', required: true, options: [] },
    { key: 'passengers', label: 'Passengers', type: 'number', required: true, options: [] },
    {
      key: 'vehicle_class',
      label: 'Vehicle',
      type: 'select',
      required: true,
      options: [
        { value: 'sedan', label: 'Luxury sedan' },
        { value: 'suv', label: 'Luxury SUV' },
      ],
    },
    { key: 'notes', label: 'Notes', type: 'textarea', required: false, options: [] },
  ],
  quote_fields: ['pickup', 'dropoff', 'pickup_at', 'passengers', 'vehicle_class'],
};

const QUOTE: Quote = {
  currency: 'USD',
  lines: [
    { rule: 'base_fare', label: 'Base fare', amount: '65.00' },
    { rule: 'gratuity', label: 'Gratuity', amount: '13.00' },
  ],
  total: '78.00',
};

describe('BookingWidget', () => {
  let fixture: ComponentFixture<BookingWidget>;
  let api: {
    config: ReturnType<typeof vi.fn>;
    quote: ReturnType<typeof vi.fn>;
    book: ReturnType<typeof vi.fn>;
  };

  const root = () => fixture.nativeElement.shadowRoot as ShadowRoot;
  const query = <T extends Element>(selector: string) => root().querySelector<T>(selector);
  const text = () => query('.rd-widget')?.textContent?.replace(/\s+/g, ' ') ?? '';

  /** Runs change detection, the quote delay and the API promises to rest. */
  async function settle(): Promise<void> {
    for (let round = 0; round < 3; round++) {
      await vi.advanceTimersByTimeAsync(QUOTE_DELAY_MS);
    }
  }

  async function create(inputs: { apiUrl?: string } = { apiUrl: 'https://api.example' }) {
    fixture = TestBed.createComponent(BookingWidget);
    fixture.componentRef.setInput('businessId', 'b-1');
    if (inputs.apiUrl) fixture.componentRef.setInput('apiUrl', inputs.apiUrl);
    await settle();
  }

  function fill(key: string, value: string): void {
    const control = query<HTMLInputElement>(`#rd-${key}`);
    if (!control) throw new Error(`no field ${key}`);
    control.value = value;
    control.dispatchEvent(new Event(control.tagName === 'SELECT' ? 'change' : 'input'));
  }

  async function fillTrip(): Promise<void> {
    fill('pickup', '1 Main St');
    fill('dropoff', 'JFK Terminal 4');
    fill('pickup_at', '2027-01-15T10:00');
    fill('passengers', '2');
    fill('vehicle_class', 'sedan');
    await settle();
  }

  beforeEach(() => {
    vi.useFakeTimers();
    api = {
      config: vi.fn().mockResolvedValue(CONFIG),
      quote: vi.fn().mockResolvedValue(QUOTE),
      book: vi.fn().mockResolvedValue({
        booking_number: 'AB12CD34',
        status: 'requested',
        estimate: { currency: 'USD', total: '78.00' },
      }),
    };
    TestBed.configureTestingModule({
      providers: [
        { provide: WidgetApi, useValue: api },
        { provide: SCRIPT_ORIGIN, useValue: 'https://script.example' },
      ],
    });
  });

  afterEach(() => vi.useRealTimers());

  it('draws the business form from its public config', async () => {
    await create();

    expect(api.config).toHaveBeenCalledWith('https://api.example', 'b-1', expect.any(AbortSignal));
    expect(query('h2')?.textContent).toContain('Book a ride with Example Car Service');
    const labels = [...root().querySelectorAll('.rd-label')].map((l) => l.textContent?.trim());
    expect(labels).toEqual([
      'Your name *',
      'Email *',
      'Pickup address *',
      'Drop-off',
      'Date and time *',
      'Passengers *',
      'Vehicle *',
      'Notes',
    ]);
    expect(query<HTMLInputElement>('#rd-email')?.type).toBe('email');
    expect(query<HTMLInputElement>('#rd-pickup_at')?.type).toBe('datetime-local');
    expect(query<HTMLInputElement>('#rd-passengers')?.type).toBe('number');
    expect(query<HTMLInputElement>('#rd-name')?.required).toBe(true);
    expect(query<HTMLInputElement>('#rd-dropoff')?.required).toBe(false);
    expect(query('textarea#rd-notes')).not.toBeNull();
    const options = [...root().querySelectorAll('#rd-vehicle_class option')];
    expect(options.map((o) => o.textContent?.trim())).toEqual([
      'Choose',
      'Luxury sedan',
      'Luxury SUV',
    ]);
  });

  it('puts the business branding on the design tokens', async () => {
    await create();

    const style = query<HTMLElement>('.rd-widget')!.style;
    expect(style.getPropertyValue('--rd-color-primary')).toBe('#0a2342');
    expect(style.getPropertyValue('--rd-color-on-primary')).toBe('#ffffff');
    expect(style.getPropertyValue('--rd-color-accent')).toBe('#c9a227');
    expect(style.getPropertyValue('--rd-font-family')).toBe('Georgia, serif');
  });

  it('calls the API where the script came from when the page names none', async () => {
    await create({});

    expect(api.config).toHaveBeenCalledWith(
      'https://script.example',
      'b-1',
      expect.any(AbortSignal),
    );
  });

  it('says so when the form cannot load', async () => {
    api.config.mockRejectedValue(new ApiError(404));

    await create();

    expect(query('[role="alert"]')?.textContent).toContain('could not load');
    expect(query('form')).toBeNull();
  });

  it('shows an instant estimate once the trip details are in', async () => {
    await create();
    expect(text()).toContain('Fill in your trip to see an instant estimate.');

    await fillTrip();

    expect(api.quote).toHaveBeenCalledTimes(1);
    expect(api.quote).toHaveBeenCalledWith(
      'https://api.example',
      'b-1',
      {
        pickup: '1 Main St',
        dropoff: 'JFK Terminal 4',
        pickup_at: '2027-01-15T10:00',
        passengers: 2,
        vehicle_class: 'sedan',
      },
      expect.any(AbortSignal),
    );
    expect(query('.rd-quote-total')?.textContent).toContain('$78.00');
    const lines = [...root().querySelectorAll('.rd-quote-lines li')];
    expect(lines.map((line) => line.textContent?.replace(/\s+/g, ''))).toEqual([
      'Basefare$65.00',
      'Gratuity$13.00',
    ]);
    expect(text()).toContain('An estimate. Example Car Service confirms the final price.');
    expect(query('.rd-quote')?.getAttribute('aria-live')).toBe('polite');
  });

  it('waits for typing to stop, and ignores fields the quote does not read', async () => {
    await create();
    await fillTrip();

    fill('pickup', '1 Main');
    fill('pickup', '1 Main Street');
    fill('name', 'Ada Lovelace');
    await settle();

    expect(api.quote).toHaveBeenCalledTimes(2);
    expect(api.quote.mock.calls[1][2].pickup).toBe('1 Main Street');
  });

  it('names the details an estimate still needs', async () => {
    api.quote.mockRejectedValue(new ApiError(422, { dropoff: 'needs a drop-off' }));
    await create();

    fill('pickup', '1 Main St');
    fill('pickup_at', '2027-01-15T10:00');
    fill('passengers', '2');
    fill('vehicle_class', 'sedan');
    await settle();

    expect(text()).toContain('To see an estimate, add: Drop-off.');
  });

  it("shows the API's own message when the distance cannot be worked out", async () => {
    const message = 'We could not work out the distance. You can still send your request.';
    api.quote.mockRejectedValue(new ApiError(422, { distance: message }));
    await create();

    await fillTrip();

    expect(query('.rd-quote')?.textContent?.trim()).toBe(message);
  });

  it('sends the request and confirms it was received', async () => {
    await create();
    fill('name', 'Ada Lovelace');
    fill('email', 'ada@example.com');
    await fillTrip();

    query<HTMLFormElement>('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
    await settle();

    expect(api.book).toHaveBeenCalledWith(
      'https://api.example',
      'b-1',
      {
        name: 'Ada Lovelace',
        email: 'ada@example.com',
        pickup: '1 Main St',
        dropoff: 'JFK Terminal 4',
        pickup_at: '2027-01-15T10:00',
        passengers: 2,
        vehicle_class: 'sedan',
      },
      '',
    );
    const heading = query<HTMLElement>('.rd-confirmation-title');
    expect(heading?.textContent).toBe('Request received');
    expect(text()).toContain('Your booking number is AB12CD34.');
    expect(root().activeElement).toBe(heading);
    expect(query('form')).toBeNull();
  });

  it('shows what the API rejected next to its field', async () => {
    api.book.mockRejectedValue(new ApiError(422, { pickup_at: 'choose a time in the future' }));
    await create();
    await fillTrip();

    query<HTMLFormElement>('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
    await settle();

    const field = query<HTMLInputElement>('#rd-pickup_at')!;
    expect(field.getAttribute('aria-invalid')).toBe('true');
    const problem = query(`#${field.getAttribute('aria-describedby')}`);
    expect(problem?.textContent).toBe('choose a time in the future');
    expect(query('[role="alert"]')?.textContent).toContain('check the highlighted details');
    expect(query('.rd-confirmation-title')).toBeNull();
  });

  it('asks for another time when the slot is taken', async () => {
    api.book.mockRejectedValue(new ApiError(409));
    await create();
    await fillTrip();

    query<HTMLFormElement>('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
    await settle();

    expect(query('[role="alert"]')?.textContent).toContain('That time is not available');
  });

  function send(): Promise<void> {
    query<HTMLFormElement>('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
    return settle();
  }

  it('moves focus to the first field the API rejected', async () => {
    api.book.mockRejectedValue(
      new ApiError(422, { pickup_at: 'choose a time in the future', passengers: 'too many' }),
    );
    await create();
    await fillTrip();

    await send();

    expect(root().activeElement).toBe(query('#rd-pickup_at'));
  });

  it('shows the messages when a rejection names no field on the form', async () => {
    api.book.mockRejectedValue(new ApiError(422, { fields: 'unknown field: colour' }));
    await create();
    await fillTrip();

    await send();

    const alert = query('[role="alert"]')?.textContent ?? '';
    expect(alert).toContain('unknown field: colour');
    expect(alert).not.toContain('highlighted');
  });

  it('asks to check a filled-in detail the quote rejected, not to add it', async () => {
    api.quote.mockRejectedValue(new ApiError(422, { passengers: 'must be at least 1' }));
    await create();

    await fillTrip();

    expect(text()).toContain('To see an estimate, check Passengers: must be at least 1.');
    expect(text()).not.toContain('add:');
  });

  it('says when there have been too many requests', async () => {
    api.book.mockRejectedValue(new ApiError(429, {}, 'Not taking more online requests today.'));
    await create();
    await fillTrip();

    await send();

    expect(query('[role="alert"]')?.textContent).toContain(
      'Not taking more online requests today.',
    );
  });

  it('sends the hidden honeypot field, which people never see', async () => {
    await create();
    await fillTrip();
    const trap = query<HTMLInputElement>('#rd-website')!;
    expect(trap.closest('[aria-hidden="true"]')).not.toBeNull();
    expect(trap.tabIndex).toBe(-1);

    fill('website', 'https://spam.example');
    await send();

    expect(api.book.mock.calls[0][3]).toBe('https://spam.example');
  });

  it('names the region by its heading only once the heading exists', async () => {
    let resolve: (config: PublicConfig) => void = () => undefined;
    api.config.mockReturnValue(new Promise<PublicConfig>((r) => (resolve = r)));
    await create();

    const region = query('section')!;
    expect(region.getAttribute('aria-labelledby')).toBeNull();
    expect(region.getAttribute('aria-label')).toBe('Booking form');

    resolve(CONFIG);
    await settle();
    expect(region.getAttribute('aria-labelledby')).toBe('rd-title');
    expect(region.getAttribute('aria-label')).toBeNull();
  });
});
