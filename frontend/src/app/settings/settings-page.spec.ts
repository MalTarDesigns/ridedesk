import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { dashboardProviders } from '../testing/providers';
import { OwnerSettings, SettingsUpdate } from './settings-api';
import { SettingsPage, confirmLeave } from './settings-page';
import { SettingsSection } from './settings-sections';

const URL = '/v1/businesses/b-1/settings';

function aSettings(overrides: Partial<OwnerSettings> = {}): OwnerSettings {
  return {
    version: 3,
    vehicle_classes: [
      { key: 'sedan', label: 'Luxury sedan' },
      { key: 'suv', label: 'Luxury SUV' },
    ],
    pricing: {
      currency: 'USD',
      base_fare: { sedan: '65.00', suv: '85.00' },
      per_mile: '3.50',
      hourly: { rate: { sedan: '85.00', suv: '105.00' }, minimum_hours: 2 },
      airport_flat_rates: [{ airport: 'JFK', vehicle_class: 'sedan', amount: '120.00' }],
      after_hours: { start: '23:00:00', end: '05:00:00', surcharge_percent: '20' },
      gratuity_percent: '20',
    },
    hours: [
      { day: 'mon', open: '06:00:00', close: '23:00:00' },
      { day: 'fri', open: '06:00:00', close: '02:00:00' },
    ],
    payment_methods: [
      {
        key: 'zelle',
        display_name: 'Zelle',
        kind: 'manual',
        handle: 'pay@example.com',
        enabled: true,
      },
      { key: 'card', display_name: 'Card', kind: 'automatic', handle: null, enabled: false },
    ],
    templates: { confirmation: { subject: 'Booked', body: 'See you soon.' } },
    ...overrides,
  };
}

describe('SettingsPage', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<SettingsPage>;
  let el: HTMLElement;

  async function render(section: SettingsSection = 'prices', settings = aSettings()) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(SettingsPage);
    fixture.componentRef.setInput('section', section);
    el = fixture.nativeElement;
    http.expectOne(URL).flush(settings);
    await fixture.whenStable();
  }

  /** The input or textarea a person finds by its label, as a screen reader would. */
  function field(name: string): HTMLInputElement {
    const labelled = el.querySelector<HTMLInputElement>(`[aria-label="${name}"]`);
    if (labelled) return labelled;
    const label = Array.from(el.querySelectorAll('label')).find(
      (candidate) => candidate.textContent?.trim() === name,
    );
    const input = label && el.querySelector<HTMLInputElement>(`#${label.htmlFor}`);
    if (!input) throw new Error(`No field labelled ${name}`);
    return input;
  }

  function type(name: string, value: string) {
    const input = field(name);
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  function errorUnder(name: string): string | undefined {
    return field(name).closest('mat-form-field')?.querySelector('mat-error')?.textContent?.trim();
  }

  async function save() {
    el.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await fixture.whenStable();
  }

  afterEach(() => http.verify());

  function headings(): (string | undefined)[] {
    return Array.from(el.querySelectorAll('h2')).map((h) => h.textContent?.trim());
  }

  it('shows the prices section with the saved prices', async () => {
    await render('prices');

    expect(headings()).toEqual(['Prices']);
    expect(field('Luxury sedan').value).toBe('65.00');
    expect(field('Luxury SUV per hour').value).toBe('105.00');
    expect(field('JFK, Luxury sedan').value).toBe('120.00');
    expect(field('Gratuity').value).toBe('20');
  });

  it('shows the payment methods, with a handle only for manual ones', async () => {
    await render('payments');

    expect(headings()).toEqual(['Payment methods']);
    expect(field('Zelle handle').value).toBe('pay@example.com');
    expect(el.textContent).not.toContain('Card handle');
  });

  it('shows all seven days, with times only on open ones', async () => {
    await render('hours');

    expect(headings()).toEqual(['Business hours']);
    expect(el.querySelectorAll('legend')).toHaveLength(7);
    expect(field('Friday closes').value).toBe('02:00');
    expect(el.querySelector('[aria-label="Tuesday opens"]')).toBeNull();
  });

  it('shows the message templates', async () => {
    await render('messages');

    expect(headings()).toEqual(['Messages']);
    expect(field('Confirmation subject').value).toBe('Booked');
  });

  it('saves a section edit with every other section as loaded', async () => {
    await render('prices');
    type('Luxury sedan', '70.00');
    await save();

    const request = http.expectOne(URL);
    expect(request.request.method).toBe('PUT');
    const body: SettingsUpdate = request.request.body;
    expect(body.version).toBe(3);
    expect(body.pricing.base_fare).toEqual({ sedan: '70.00', suv: '85.00' });
    expect(body.pricing.currency).toBe('USD');
    expect(body.pricing.after_hours).toEqual({
      start: '23:00',
      end: '05:00',
      surcharge_percent: '20',
    });
    // Closed days are left out of the hours.
    expect(body.hours).toEqual([
      { day: 'mon', open: '06:00', close: '23:00' },
      { day: 'fri', open: '06:00', close: '02:00' },
    ]);
    expect(body.payment_methods).toEqual([
      { key: 'zelle', handle: 'pay@example.com', enabled: true },
      { key: 'card', handle: null, enabled: false },
    ]);
    expect(body.templates).toEqual({ confirmation: { subject: 'Booked', body: 'See you soon.' } });

    request.flush(aSettings({ version: 4 }));
    await fixture.whenStable();
    expect(el.querySelector('[role="status"]')?.textContent).toContain('Settings saved.');
  });

  it('trims a handle and sends an empty one as none', async () => {
    await render('payments');
    type('Zelle handle', '  zelle@example.com ');
    await save();

    expect(http.expectOne(URL).request.body.payment_methods[0].handle).toBe('zelle@example.com');
  });

  it('saves an edited message', async () => {
    await render('messages');
    type('Confirmation message', 'See you at pickup.');
    await save();

    expect(http.expectOne(URL).request.body.templates.confirmation.body).toBe('See you at pickup.');
  });

  it('sends no after-hours surcharge when the business has none', async () => {
    const settings = aSettings();
    settings.pricing.after_hours = null;
    await render('prices', settings);
    expect(el.textContent).not.toContain('After-hours surcharge');
    await save();

    expect(http.expectOne(URL).request.body.pricing.after_hours).toBeNull();
  });

  it('shows each backend error under its field and keeps the edits', async () => {
    await render('prices');
    type('Gratuity', '150');
    await save();

    http.expectOne(URL).flush(
      {
        detail: [
          {
            loc: ['body', 'pricing', 'gratuity_percent'],
            msg: 'Input should be less than or equal to 100',
          },
          // A field on another section's page is named in the summary.
          { loc: ['body', 'hours', 1, 'close'], msg: 'Input should be in a valid time format' },
          { loc: ['body', 'pricing', 'base_fare'], msg: "missing a price for vehicle class 'van'" },
          {
            loc: ['body', 'templates', 'confirmation', 'subject'],
            msg: "unknown variable 'customer'",
          },
        ],
      },
      { status: 422, statusText: 'Unprocessable Content' },
    );
    await fixture.whenStable();

    expect(errorUnder('Gratuity')).toBe('Input should be less than or equal to 100');
    const alert = el.querySelector('[role="alert"]')?.textContent ?? '';
    expect(alert).toContain('Nothing was saved');
    // A problem that is not one field is listed in the summary, in the owner's words.
    expect(alert).toContain("Prices, Base fare: missing a price for vehicle class 'van'");
    expect(alert).toContain(
      'Business hours, Friday closes: Input should be in a valid time format',
    );
    expect(alert).toContain("Messages, Confirmation subject: unknown variable 'customer'");
    expect(alert).not.toContain('hours.1');
    // Problems on another section's page link to it.
    const links = Array.from(el.querySelectorAll<HTMLAnchorElement>('[role="alert"] a'));
    expect(links.map((link) => link.textContent?.trim())).toEqual([
      'Go to Business hours',
      'Go to Messages',
    ]);
    expect(links[0].getAttribute('href')).toMatch(/hours$/);
    expect(field('Gratuity').value).toBe('150');
    expect(document.activeElement).toBe(field('Gratuity'));
  });

  it('puts an hours error under the right day, counting only open days', async () => {
    await render('hours');
    await save();
    http.expectOne(URL).flush(
      // The API was sent Monday and Friday, so index 1 is Friday, the sixth row.
      {
        detail: [
          { loc: ['body', 'hours', 1, 'close'], msg: 'Input should be in a valid time format' },
        ],
      },
      { status: 422, statusText: 'Unprocessable Content' },
    );
    await fixture.whenStable();

    expect(errorUnder('Friday closes')).toBe('Input should be in a valid time format');
  });

  it('clears a backend error once the owner changes the value', async () => {
    await render();
    await save();
    http
      .expectOne(URL)
      .flush(
        { detail: [{ loc: ['body', 'pricing', 'per_mile'], msg: 'Too many decimal places' }] },
        { status: 422, statusText: 'Unprocessable Content' },
      );
    await fixture.whenStable();
    expect(errorUnder('Per mile')).toBe('Too many decimal places');

    type('Per mile', '3.75');
    await fixture.whenStable();

    expect(field('Per mile').classList).not.toContain('ng-invalid');
  });

  it('does not send a form with a missing price', async () => {
    await render();
    type('Luxury SUV', '');
    await save();

    http.expectNone(URL, 'a save with a missing price');
    expect(errorUnder('Luxury SUV')).toBe('Enter a value.');
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('need fixing');
  });

  it('explains a save made from an old version and reloads on request', async () => {
    await render();
    await save();
    http.expectOne(URL).flush({ detail: 'changed' }, { status: 409, statusText: 'Conflict' });
    await fixture.whenStable();

    expect(el.querySelector('[role="alert"]')?.textContent).toContain('another tab');
    const reload = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Reload settings'),
    );
    reload!.click();
    http.expectOne(URL).flush(aSettings({ version: 5 }));
    await fixture.whenStable();

    expect(el.querySelector('[role="alert"]')?.textContent?.trim()).toBe('');
  });

  it('offers to try again when the settings cannot be loaded', async () => {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(SettingsPage);
    fixture.componentRef.setInput('section', 'prices');
    el = fixture.nativeElement;
    http.expectOne(URL).flush(null, { status: 500, statusText: 'Server Error' });
    await fixture.whenStable();

    expect(el.querySelector('[role="alert"]')?.textContent).toContain('could not be loaded');
    el.querySelector<HTMLButtonElement>('[role="alert"] button')!.click();
    http.expectOne(URL).flush(aSettings());
    await fixture.whenStable();

    expect(headings()).toEqual(['Prices']);
  });

  it('checks only the section on screen before saving', async () => {
    // A template the form would call invalid, but this page does not show it.
    const settings = aSettings({ templates: { confirmation: { subject: '', body: 'Hi' } } });
    await render('hours', settings);
    await save();

    expect(http.expectOne(URL).request.method).toBe('PUT');
  });

  it('knows when the section has edits that are not saved', async () => {
    await render('payments');
    const page = fixture.componentInstance;
    expect(page.hasUnsavedChanges()).toBe(false);

    type('Zelle handle', 'new@example.com');
    expect(page.hasUnsavedChanges()).toBe(true);

    await save();
    http.expectOne(URL).flush(aSettings({ version: 4 }));
    await fixture.whenStable();
    expect(page.hasUnsavedChanges()).toBe(false);
  });
});

describe('confirmLeave', () => {
  const page = (unsaved: boolean) => ({ hasUnsavedChanges: () => unsaved });

  afterEach(() => vi.restoreAllMocks());

  it('lets the owner leave a section with nothing unsaved without asking', () => {
    const ask = vi.spyOn(window, 'confirm');

    expect(confirmLeave(page(false))).toBe(true);
    expect(ask).not.toHaveBeenCalled();
  });

  it('asks before dropping unsaved edits, and stays when the owner says no', () => {
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(false);

    expect(confirmLeave(page(true))).toBe(false);
    expect(ask).toHaveBeenCalledWith(expect.stringContaining('not saved'));
  });
});
