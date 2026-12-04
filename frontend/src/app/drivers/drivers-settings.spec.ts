import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { aDriver } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { DriversSettings } from './drivers-settings';

describe('DriversSettings', () => {
  let http: HttpTestingController;
  const url = '/v1/businesses/b-1/drivers';

  async function render(
    drivers = [aDriver(), aDriver({ id: 'd-2', name: 'Lee Old', active: false })],
  ) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(DriversSettings);
    await fixture.whenStable();
    http.expectOne(url).flush(drivers);
    await fixture.whenStable();
    return fixture;
  }

  const button = (el: HTMLElement, label: string) =>
    Array.from(el.querySelectorAll('button')).find(
      (b) => (b.getAttribute('aria-label') ?? b.textContent!.trim()) === label,
    )!;
  const rows = (el: HTMLElement) =>
    Array.from(el.querySelectorAll('ul[aria-label="Drivers"] > li')).map((li) =>
      li.textContent!.replace(/\s+/g, ' ').trim(),
    );
  const names = (el: HTMLElement) =>
    Array.from(el.querySelectorAll('.name')).map((n) => n.textContent!.replace(/\s+/g, ' ').trim());
  function type(el: HTMLElement, label: string, value: string) {
    const input = Array.from(el.querySelectorAll('mat-form-field'))
      .find((f) => f.querySelector('mat-label')!.textContent!.trim() === label)!
      .querySelector('input')!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  afterEach(() => http.verify());

  it('lists drivers with their phone, email and whether they are active', async () => {
    const fixture = await render();
    const el: HTMLElement = fixture.nativeElement;

    expect(rows(el)[0]).toContain('Sam Rivera');
    expect(rows(el)[0]).toContain('sam@example.com');
    expect(el.querySelector('a[href="tel:+1 555 0101"]')).not.toBeNull();
    expect(rows(el)[1]).toContain('Lee Old Inactive');
    expect(button(el, 'Deactivate Sam Rivera')).toBeTruthy();
    expect(button(el, 'Reactivate Lee Old')).toBeTruthy();
  });

  it('adds a driver, with a blank email sent as none', async () => {
    const fixture = await render([]);
    const el: HTMLElement = fixture.nativeElement;
    expect(el.textContent).toContain('No drivers yet');

    button(el, 'Add a driver').click();
    await fixture.whenStable();
    expect(document.activeElement).toBe(el.querySelector('input[formcontrolname="name"]'));
    type(el, 'Name', '  Alex Kim ');
    type(el, 'Phone', '+1 555 0102');
    button(el, 'Save driver').click();

    const request = http.expectOne({ method: 'POST', url });
    expect(request.request.body).toEqual({
      name: 'Alex Kim',
      phone: '+1 555 0102',
      email: null,
      active: true,
    });
    request.flush(aDriver({ id: 'd-9', name: 'Alex Kim', phone: '+1 555 0102', email: null }));
    await fixture.whenStable();

    expect(names(el)).toEqual(['Alex Kim']);
    expect(el.querySelector('form')).toBeNull();
    // Focus goes back to where the owner started.
    expect(document.activeElement).toBe(button(el, 'Add a driver'));
    expect(el.querySelector('[role="status"]')!.textContent).toContain('Saved Alex Kim.');
  });

  it('checks the form before sending it', async () => {
    const fixture = await render([]);
    const el: HTMLElement = fixture.nativeElement;

    button(el, 'Add a driver').click();
    await fixture.whenStable();
    type(el, 'Email (optional)', 'not an email');
    button(el, 'Save driver').click();
    await fixture.whenStable();

    expect(el.textContent).toContain("Enter the driver's name.");
    expect(el.textContent).toContain('Enter a phone number.');
    expect(el.textContent).toContain('Enter an email like name@example.com.');
    // Nothing was sent; afterEach verifies there is no open request.
  });

  it.each(['call me', '555', '+1 555 0101 ext 4', '1'.repeat(26)])(
    'refuses %s as a phone number, the same way the API does',
    async (phone) => {
      const fixture = await render([]);
      const el: HTMLElement = fixture.nativeElement;

      button(el, 'Add a driver').click();
      await fixture.whenStable();
      type(el, 'Name', 'Alex Kim');
      type(el, 'Phone', phone);
      button(el, 'Save driver').click();
      await fixture.whenStable();

      expect(el.textContent).toContain('Enter a phone number like +1 555 0101.');
    },
  );

  it('keeps an email to 254 characters', async () => {
    const fixture = await render([]);
    const el: HTMLElement = fixture.nativeElement;

    button(el, 'Add a driver').click();
    await fixture.whenStable();
    type(el, 'Name', 'Alex Kim');
    type(el, 'Phone', '+1 555 0102');
    type(el, 'Email (optional)', 'a'.repeat(243) + '@example.com');
    button(el, 'Save driver').click();
    await fixture.whenStable();

    expect(el.textContent).toContain('Use 254 characters or fewer.');
  });

  it('edits a driver in place', async () => {
    const fixture = await render();
    const el: HTMLElement = fixture.nativeElement;

    button(el, 'Edit Sam Rivera').click();
    await fixture.whenStable();
    expect(el.querySelector('form')!.getAttribute('aria-label')).toBe('Edit Sam Rivera');
    type(el, 'Phone', '+1 555 0199');
    button(el, 'Save driver').click();

    const request = http.expectOne({ method: 'PUT', url: `${url}/d-1` });
    expect(request.request.body).toEqual({
      name: 'Sam Rivera',
      phone: '+1 555 0199',
      email: 'sam@example.com',
      active: true,
    });
    request.flush({ ...aDriver({ phone: '+1 555 0199' }), upcoming_rides: 0 });
    await fixture.whenStable();

    expect(rows(el)[0]).toContain('+1 555 0199');
  });

  it('shows the API’s message on the field it names', async () => {
    const fixture = await render();
    const el: HTMLElement = fixture.nativeElement;

    button(el, 'Edit Sam Rivera').click();
    await fixture.whenStable();
    button(el, 'Save driver').click();
    http
      .expectOne(`${url}/d-1`)
      .flush(
        { detail: [{ loc: ['body', 'email'], msg: 'String should match pattern', type: 'x' }] },
        { status: 422, statusText: 'Unprocessable Content' },
      );
    await fixture.whenStable();

    expect(el.querySelector('mat-error')!.textContent).toContain('String should match pattern');
  });

  it('deactivates and reactivates a driver, who stays on the list', async () => {
    const fixture = await render();
    const el: HTMLElement = fixture.nativeElement;

    button(el, 'Deactivate Sam Rivera').click();
    const request = http.expectOne({ method: 'PUT', url: `${url}/d-1` });
    expect(request.request.body.active).toBe(false);
    request.flush({ ...aDriver({ active: false }), upcoming_rides: 0 });
    await fixture.whenStable();

    // Inactive drivers sort after active ones, then by name.
    expect(names(el)).toEqual(['Lee Old Inactive', 'Sam Rivera Inactive']);
    expect(el.querySelector('[role="status"]')!.textContent).toContain(
      'Sam Rivera is deactivated.',
    );

    button(el, 'Reactivate Sam Rivera').click();
    const again = http.expectOne({ method: 'PUT', url: `${url}/d-1` });
    expect(again.request.body.active).toBe(true);
    again.flush({ ...aDriver(), upcoming_rides: 0 });
    await fixture.whenStable();

    expect(names(el)).toEqual(['Sam Rivera', 'Lee Old Inactive']);
  });

  it('says so when the list cannot be loaded', async () => {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(DriversSettings);
    await fixture.whenStable();
    http.expectOne(url).flush(null, { status: 500, statusText: 'Error' });
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Could not load your drivers',
    );
  });
  it('warns when a deactivated driver is still on upcoming rides, with a way to them', async () => {
    const fixture = await render();
    const el: HTMLElement = fixture.nativeElement;

    button(el, 'Deactivate Sam Rivera').click();
    http.expectOne(`${url}/d-1`).flush({ ...aDriver({ active: false }), upcoming_rides: 2 });
    await fixture.whenStable();

    const warning: HTMLElement = el.querySelector('.reassign')!;
    expect(warning.textContent).toContain(
      'Sam Rivera is still on 2 upcoming rides. They now show as needing a driver.',
    );
    expect(warning.querySelector('a')!.getAttribute('href')).toBe('/bookings?unassigned=true');
  });
});
