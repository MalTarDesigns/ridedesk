import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { dashboardProviders } from '../testing/providers';
import { ReminderQueue } from './reminder-queue';
import { Reminder } from './reminders-api';

function aReminder(overrides: Partial<Reminder> = {}): Reminder {
  return {
    id: 'r-1',
    booking_id: 'k-1',
    // 10:00 in New York
    pickup_at: '2026-12-05T15:00:00Z',
    recipient: 'ada@example.com',
    subject: 'Reminder: your ride on Sat 5 Dec 2026, 10:00 AM',
    body: 'Hi Ada, this is a reminder of your ride.\n\nBooking number: 1A2B3C4D',
    created_at: '2026-12-04T15:00:00Z',
    ...overrides,
  };
}

describe('ReminderQueue', () => {
  let http: HttpTestingController;

  async function render(reminders: Reminder[] = [aReminder()]) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(ReminderQueue);
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/reminders').flush(reminders);
    await fixture.whenStable();
    return fixture;
  }

  function buttons(root: HTMLElement, label: 'Send' | 'Skip'): HTMLButtonElement[] {
    return Array.from(root.querySelectorAll<HTMLButtonElement>('.card button')).filter(
      (button) => button.textContent?.trim() === label,
    );
  }

  afterEach(() => http.verify());

  it('lists each reminder with its ride time, recipient and text', async () => {
    const fixture = await render([
      aReminder(),
      aReminder({ id: 'r-2', recipient: 'grace@example.com' }),
    ]);
    const cards: NodeListOf<HTMLElement> = fixture.nativeElement.querySelectorAll('.card');

    expect(cards).toHaveLength(2);
    expect(cards[0].textContent).toContain('Ride Sat, Dec 5, 10:00 AM');
    expect(cards[0].textContent).toContain('To ada@example.com');
    expect(cards[0].textContent).toContain('Reminder: your ride on Sat 5 Dec 2026');
    expect(cards[0].textContent).toContain('Booking number: 1A2B3C4D');
    expect(cards[1].textContent).toContain('To grace@example.com');
  });

  it('sends a reminder and takes it off the list', async () => {
    const fixture = await render();
    const root: HTMLElement = fixture.nativeElement;

    buttons(root, 'Send')[0].click();
    await fixture.whenStable();
    expect(buttons(root, 'Send')[0].disabled).toBe(true);
    const request = http.expectOne('/v1/businesses/b-1/reminders/r-1/approve');
    expect(request.request.method).toBe('POST');
    request.flush({ id: 'r-1', status: 'sent', recipient: 'ada@example.com', error: null });
    await fixture.whenStable();

    expect(root.querySelectorAll('.card')).toHaveLength(0);
    expect(root.querySelector('[role="status"]')!.textContent).toContain(
      'Reminder sent to ada@example.com.',
    );
    expect(root.textContent).toContain('No reminders waiting');
  });

  it('skips a reminder', async () => {
    const fixture = await render();
    const root: HTMLElement = fixture.nativeElement;

    buttons(root, 'Skip')[0].click();
    await fixture.whenStable();
    http
      .expectOne('/v1/businesses/b-1/reminders/r-1/skip')
      .flush({ id: 'r-1', status: 'skipped', recipient: 'ada@example.com', error: null });
    await fixture.whenStable();

    expect(root.querySelectorAll('.card')).toHaveLength(0);
    expect(root.querySelector('[role="status"]')!.textContent).toContain('Reminder skipped.');
  });

  it('says when the provider failed, so the owner can call instead', async () => {
    const fixture = await render();
    const root: HTMLElement = fixture.nativeElement;

    buttons(root, 'Send')[0].click();
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/reminders/r-1/approve').flush({
      id: 'r-1',
      status: 'failed',
      recipient: 'ada@example.com',
      error: 'provider is down',
    });
    await fixture.whenStable();

    expect(root.querySelector('[role="status"]')!.textContent).toContain(
      'could not be sent (provider is down). Call the customer instead.',
    );
  });

  it('shows why an action was refused on its card and keeps it', async () => {
    const fixture = await render();
    const root: HTMLElement = fixture.nativeElement;

    buttons(root, 'Send')[0].click();
    await fixture.whenStable();
    http
      .expectOne('/v1/businesses/b-1/reminders/r-1/approve')
      .flush(
        { detail: 'This ride is no longer coming up' },
        { status: 409, statusText: 'Conflict' },
      );
    await fixture.whenStable();

    const card: HTMLElement = root.querySelector('.card')!;
    expect(card.querySelector('[role="alert"]')!.textContent).toContain(
      'This ride is no longer coming up.',
    );
    expect(buttons(root, 'Send')[0].disabled).toBe(false);
  });

  it('asks to try again when the server cannot be reached', async () => {
    const fixture = await render();
    const root: HTMLElement = fixture.nativeElement;

    buttons(root, 'Skip')[0].click();
    await fixture.whenStable();
    http
      .expectOne('/v1/businesses/b-1/reminders/r-1/skip')
      .flush(null, { status: 500, statusText: 'Error' });
    await fixture.whenStable();

    expect(root.querySelector('.card [role="alert"]')!.textContent).toContain(
      'That did not go through. Try again.',
    );
  });

  it('talks about upcoming rides, not only tomorrow', async () => {
    const fixture = await render([]);

    const text = fixture.nativeElement.textContent;
    expect(text).toContain('Reminders for upcoming rides wait here');
    expect(text).toContain('No reminders waiting.');
    expect(text).not.toContain('tomorrow');
  });

  it('moves focus to the next card, then to the heading once the list is empty', async () => {
    const fixture = await render([aReminder(), aReminder({ id: 'r-2' })]);
    const root: HTMLElement = fixture.nativeElement;

    buttons(root, 'Send')[0].click();
    http
      .expectOne('/v1/businesses/b-1/reminders/r-1/approve')
      .flush({ id: 'r-1', status: 'sent', recipient: 'ada@example.com', error: null });
    await fixture.whenStable();
    expect(document.activeElement).toBe(root.querySelector('#reminder-card-r-2'));

    buttons(root, 'Skip')[0].click();
    http
      .expectOne('/v1/businesses/b-1/reminders/r-2/skip')
      .flush({ id: 'r-2', status: 'skipped', recipient: 'ada@example.com', error: null });
    await fixture.whenStable();
    expect(document.activeElement).toBe(root.querySelector('h2'));
  });

  it('keeps each card busy on its own while two actions are in flight', async () => {
    const fixture = await render([aReminder(), aReminder({ id: 'r-2' })]);
    const root: HTMLElement = fixture.nativeElement;

    buttons(root, 'Send')[0].click();
    buttons(root, 'Skip')[1].click();
    await fixture.whenStable();
    expect(buttons(root, 'Send').map((b) => b.disabled)).toEqual([true, true]);

    http
      .expectOne('/v1/businesses/b-1/reminders/r-1/approve')
      .flush({ id: 'r-1', status: 'sent', recipient: 'ada@example.com', error: null });
    await fixture.whenStable();
    // r-1 is gone; r-2 is still waiting for its own answer.
    expect(buttons(root, 'Skip').map((b) => b.disabled)).toEqual([true]);

    http
      .expectOne('/v1/businesses/b-1/reminders/r-2/skip')
      .flush({ id: 'r-2', status: 'skipped', recipient: 'ada@example.com', error: null });
    await fixture.whenStable();
    expect(root.querySelectorAll('.card')).toHaveLength(0);
  });

  it('drops a card that was already sent or skipped elsewhere, and says so', async () => {
    const fixture = await render([aReminder(), aReminder({ id: 'r-2' })]);
    const root: HTMLElement = fixture.nativeElement;

    buttons(root, 'Send')[0].click();
    http
      .expectOne('/v1/businesses/b-1/reminders/r-1/approve')
      .flush({ detail: 'This reminder is already sent' }, { status: 409, statusText: 'Conflict' });
    await fixture.whenStable();

    expect(root.querySelectorAll('.card')).toHaveLength(1);
    expect(root.querySelector('[role="status"]')!.textContent).toContain(
      'This reminder is already sent.',
    );
    expect(document.activeElement).toBe(root.querySelector('#reminder-card-r-2'));
  });

  it('shows a load error with a way to try again', async () => {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(ReminderQueue);
    await fixture.whenStable();
    http
      .expectOne('/v1/businesses/b-1/reminders')
      .flush(null, { status: 500, statusText: 'Error' });
    await fixture.whenStable();

    const alert: HTMLElement = fixture.nativeElement.querySelector('[role="alert"]');
    expect(alert.textContent).toContain('Could not load reminders');

    alert.querySelector('button')!.click();
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/reminders').flush([aReminder()]);
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelectorAll('.card')).toHaveLength(1);
  });
});
