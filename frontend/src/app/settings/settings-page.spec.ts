import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { dashboardProviders } from '../testing/providers';
import { OwnerSettings, SettingsUpdate } from './settings-api';
import { SettingsPage } from './settings-page';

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

  async function render(settings = aSettings()) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(SettingsPage);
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

  it('shows the four sections with the saved values', async () => {
    await render();

    const headings = Array.from(el.querySelectorAll('h2')).map((h) => h.textContent?.trim());
    expect(headings).toEqual(['Prices', 'Payment methods', 'Business hours', 'Messages']);
    expect(field('Luxury sedan').value).toBe('65.00');
    expect(field('Luxury SUV per hour').value).toBe('105.00');
    expect(field('JFK, Luxury sedan').value).toBe('120.00');
    expect(field('Zelle handle').value).toBe('pay@example.com');
    expect(field('Friday closes').value).toBe('02:00');
    expect(field('Confirmation subject').value).toBe('Booked');
    // Closed days show no times, and an online method has no handle to edit.
    expect(el.querySelector('[aria-label="Tuesday opens"]')).toBeNull();
    expect(el.textContent).not.toContain('Card handle');
  });

  it('saves the edits with the version it loaded, leaving closed days out', async () => {
    await render();
    type('Luxury sedan', '70.00');
    type('Zelle handle', '  zelle@example.com ');
    type('Confirmation message', 'See you at pickup.');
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
    expect(body.hours).toEqual([
      { day: 'mon', open: '06:00', close: '23:00' },
      { day: 'fri', open: '06:00', close: '02:00' },
    ]);
    expect(body.payment_methods).toEqual([
      { key: 'zelle', handle: 'zelle@example.com', enabled: true },
      { key: 'card', handle: null, enabled: false },
    ]);
    expect(body.templates['confirmation'].body).toBe('See you at pickup.');

    request.flush(aSettings({ version: 4 }));
    await fixture.whenStable();
    expect(el.querySelector('[role="status"]')?.textContent).toContain('Settings saved.');
  });

  it('sends no after-hours surcharge when the business has none', async () => {
    const settings = aSettings();
    settings.pricing.after_hours = null;
    await render(settings);
    expect(el.textContent).not.toContain('After-hours surcharge');
    await save();

    expect(http.expectOne(URL).request.body.pricing.after_hours).toBeNull();
  });

  it('shows each backend error under its field and keeps the edits', async () => {
    await render();
    type('Gratuity', '150');
    await save();

    http.expectOne(URL).flush(
      {
        detail: [
          {
            loc: ['body', 'pricing', 'gratuity_percent'],
            msg: 'Input should be less than or equal to 100',
          },
          // The API counts the open days it was sent: index 1 is Friday, the sixth row.
          { loc: ['body', 'hours', 1, 'close'], msg: 'Input should be in a valid time format' },
          { loc: ['body', 'pricing', 'base_fare'], msg: "missing a price for vehicle class 'van'" },
        ],
      },
      { status: 422, statusText: 'Unprocessable Content' },
    );
    await fixture.whenStable();

    expect(errorUnder('Gratuity')).toBe('Input should be less than or equal to 100');
    expect(errorUnder('Friday closes')).toBe('Input should be in a valid time format');
    const alert = el.querySelector('[role="alert"]')?.textContent ?? '';
    expect(alert).toContain('Nothing was saved');
    // A problem that is not one field is listed in the summary instead.
    expect(alert).toContain("pricing.base_fare: missing a price for vehicle class 'van'");
    expect(field('Gratuity').value).toBe('150');
    expect(document.activeElement).toBe(field('Gratuity'));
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
    el = fixture.nativeElement;
    http.expectOne(URL).flush(null, { status: 500, statusText: 'Server Error' });
    await fixture.whenStable();

    expect(el.querySelector('[role="alert"]')?.textContent).toContain('could not be loaded');
    el.querySelector<HTMLButtonElement>('[role="alert"] button')!.click();
    http.expectOne(URL).flush(aSettings());
    await fixture.whenStable();

    expect(el.querySelectorAll('h2')).toHaveLength(4);
  });
});
