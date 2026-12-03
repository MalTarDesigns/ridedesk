import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Booking } from './booking';
import { aBooking, aDriver } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { DriverAssignment } from './driver-assignment';

describe('DriverAssignment', () => {
  let http: HttpTestingController;
  const assignUrl = '/v1/businesses/b-1/bookings/k-1/driver';
  const sam = aDriver();
  const alex = aDriver({ id: 'd-2', name: 'Alex Kim' });
  const gone = aDriver({ id: 'd-3', name: 'Lee Old', active: false });

  async function render(booking = aBooking(), drivers = [alex, sam, gone]) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(DriverAssignment);
    fixture.componentRef.setInput('booking', booking);
    const saved: Booking[] = [];
    fixture.componentInstance.changed.subscribe((b) => {
      saved.push(b);
      fixture.componentRef.setInput('booking', b);
    });
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/drivers').flush(drivers);
    await fixture.whenStable();
    return { fixture, saved };
  }

  const toggles = (el: HTMLElement) =>
    Array.from(el.querySelectorAll<HTMLButtonElement>('mat-button-toggle button'));
  const pressed = (el: HTMLElement) =>
    toggles(el)
      .filter((b) => b.getAttribute('aria-checked') === 'true')
      .map((b) => b.textContent!.replace(/\s+/g, ' ').trim());

  afterEach(() => http.verify());

  it('lists the active drivers to choose from, and says none is assigned', async () => {
    const { fixture } = await render();
    const el: HTMLElement = fixture.nativeElement;

    expect(toggles(el).map((b) => b.textContent!.trim())).toEqual(['Alex Kim', 'Sam Rivera']);
    expect(el.textContent).toContain('Not assigned yet');
    expect(el.querySelector('mat-button-toggle-group')!.getAttribute('aria-label')).toBe(
      'Driver for this ride',
    );
  });

  it('assigns a driver in one tap and saves at once', async () => {
    const { fixture, saved } = await render();
    const el: HTMLElement = fixture.nativeElement;

    toggles(el)[1].click();
    const request = http.expectOne({ method: 'PUT', url: assignUrl });
    expect(request.request.body).toEqual({ driver_id: 'd-1' });
    request.flush(aBooking({ driver_id: 'd-1' }));
    await fixture.whenStable();

    expect(saved.map((b) => b.driver_id)).toEqual(['d-1']);
    expect(pressed(el)).toEqual(['Sam Rivera']);
    expect(el.querySelector('[role="status"]')!.textContent).toContain(
      'Sam Rivera is on this ride.',
    );
  });

  it('changes the driver with one tap, and unassigns him', async () => {
    const { fixture, saved } = await render(aBooking({ driver_id: 'd-1' }));
    const el: HTMLElement = fixture.nativeElement;
    expect(pressed(el)).toEqual(['Sam Rivera']);

    toggles(el)[0].click();
    http.expectOne(assignUrl).flush(aBooking({ driver_id: 'd-2' }));
    await fixture.whenStable();
    expect(pressed(el)).toEqual(['Alex Kim']);

    const unassign = Array.from(el.querySelectorAll('button')).find((b) =>
      b.textContent!.includes('Unassign'),
    )!;
    unassign.click();
    const cleared = http.expectOne(assignUrl);
    expect(cleared.request.body).toEqual({ driver_id: null });
    cleared.flush(aBooking({ driver_id: null }));
    await fixture.whenStable();

    expect(saved.map((b) => b.driver_id)).toEqual(['d-2', null]);
    expect(pressed(el)).toEqual([]);
    expect(el.textContent).toContain('Not assigned yet');
  });

  it('keeps a deactivated driver who is still on the ride, but not as a choice', async () => {
    const { fixture } = await render(aBooking({ driver_id: 'd-3' }));
    const old = toggles(fixture.nativeElement).find((b) => b.textContent!.includes('Lee Old'))!;

    expect(old.textContent).toContain('(inactive)');
    expect(old.disabled).toBe(true);
    expect(pressed(fixture.nativeElement)).toEqual(['Lee Old (inactive)']);
  });

  it('puts the old driver back and says so when saving fails', async () => {
    const { fixture, saved } = await render(aBooking({ driver_id: 'd-2' }));
    const el: HTMLElement = fixture.nativeElement;

    toggles(el)[1].click();
    http.expectOne(assignUrl).flush(null, { status: 500, statusText: 'Error' });
    await fixture.whenStable();

    expect(saved).toEqual([]);
    expect(pressed(el)).toEqual(['Alex Kim']);
    expect(el.querySelector('[role="alert"]')!.textContent).toContain('Could not save the driver');
  });

  it('points to Settings when there are no drivers yet', async () => {
    const { fixture } = await render(aBooking(), [gone]);
    const link: HTMLAnchorElement = fixture.nativeElement.querySelector('a');

    expect(toggles(fixture.nativeElement)).toEqual([]);
    expect(link.getAttribute('href')).toBe('/settings/drivers');
  });

  describe('sending the ride details', () => {
    const detailsUrl = '/v1/businesses/b-1/bookings/k-1/driver/details';
    const sendButton = (el: HTMLElement, label: string) =>
      Array.from(el.querySelectorAll<HTMLButtonElement>('.send button')).find(
        (b) => b.textContent!.trim() === label,
      );
    const result = (el: HTMLElement) =>
      el.querySelector('.send [role="status"]')!.textContent!.trim();

    it('is offered only once a driver is on the ride', async () => {
      const { fixture } = await render();

      expect(fixture.nativeElement.querySelector('.send')).toBeNull();
    });

    it('offers only the channels the driver has a contact for', async () => {
      const noEmail = aDriver({ email: null });
      const { fixture } = await render(aBooking({ driver_id: 'd-1' }), [noEmail]);
      const el: HTMLElement = fixture.nativeElement;

      expect(el.querySelector('.send h3')!.textContent).toContain('Sam Rivera');
      expect(sendButton(el, 'Send by text')).toBeTruthy();
      expect(sendButton(el, 'Send by email')).toBeUndefined();
    });

    it('sends by the chosen channel and says it went', async () => {
      const { fixture } = await render(aBooking({ driver_id: 'd-1' }));
      const el: HTMLElement = fixture.nativeElement;

      sendButton(el, 'Send by email')!.click();
      await fixture.whenStable();
      expect(sendButton(el, 'Send by text')!.disabled).toBe(true);
      const request = http.expectOne({ method: 'POST', url: detailsUrl });
      expect(request.request.body).toEqual({ channel: 'email' });
      request.flush({ sent: true, problem: null });
      await fixture.whenStable();

      expect(result(el)).toBe('Ride details sent to Sam Rivera by email.');
    });

    it('shows why the details did not go out, and keeps the ride as it was', async () => {
      const { fixture, saved } = await render(aBooking({ driver_id: 'd-1' }));
      const el: HTMLElement = fixture.nativeElement;

      sendButton(el, 'Send by text')!.click();
      http.expectOne(detailsUrl).flush({
        sent: false,
        problem: 'sms is turned off for this deployment',
      });
      await fixture.whenStable();

      expect(result(el)).toBe('Not sent: sms is turned off for this deployment.');
      expect(el.querySelector('.send [role="status"]')!.classList).toContain('error');
      expect(saved).toEqual([]);
      expect(pressed(el)).toEqual(['Sam Rivera']);
    });

    it('says so when RideDesk cannot be reached', async () => {
      const { fixture } = await render(aBooking({ driver_id: 'd-1' }));
      const el: HTMLElement = fixture.nativeElement;

      sendButton(el, 'Send by text')!.click();
      http.expectOne(detailsUrl).flush(null, { status: 500, statusText: 'Error' });
      await fixture.whenStable();

      expect(result(el)).toContain('Could not reach RideDesk');
    });
  });
});
