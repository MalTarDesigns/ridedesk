import { Clipboard } from '@angular/cdk/clipboard';
import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { FORM } from '../testing/fixtures';
import { anApproved, anInboxItem } from '../testing/inbox-fixtures';
import { dashboardProviders } from '../testing/providers';
import { InboxPage } from './inbox-page';

describe('InboxPage', () => {
  let http: HttpTestingController;

  async function render(reminders: unknown[] = []) {
    TestBed.configureTestingModule({
      providers: [...dashboardProviders(), { provide: Clipboard, useValue: { copy: () => true } }],
    });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(InboxPage);
    await fixture.whenStable();
    // The reminders section loads on its own; its own spec covers it.
    http.expectOne('/v1/businesses/b-1/reminders').flush(reminders);
    return fixture;
  }

  function load(requests = [anInboxItem()]) {
    http.expectOne('/v1/businesses/b-1/inbox').flush(requests);
    http.expectOne('/v1/businesses/b-1/booking-form').flush(FORM);
  }

  afterEach(() => http.verify());

  it('lists the requests waiting for the owner', async () => {
    const fixture = await render();
    load([
      anInboxItem(),
      anInboxItem({ id: 'k-2', fields: { name: 'Grace Hopper', pickup: '1 Main St' } }),
    ]);
    await fixture.whenStable();

    const list = fixture.nativeElement.querySelector('[aria-label="Requests waiting for you"]');
    const names = [...list.querySelectorAll('h2')].map((h: HTMLElement) => h.textContent);
    expect(names).toEqual(['Ada Lovelace', 'Grace Hopper']);
  });

  it('takes a handled request off the list and says so', async () => {
    const fixture = await render();
    load();
    await fixture.whenStable();

    const approve = [...fixture.nativeElement.querySelectorAll('button')].find(
      (b: HTMLButtonElement) => b.textContent?.trim() === 'Approve',
    ) as HTMLButtonElement;
    approve.click();
    http.expectOne('/v1/businesses/b-1/bookings/k-1/approve').flush(anApproved());
    await fixture.whenStable();

    expect(fixture.nativeElement.textContent).toContain('No requests waiting');
    expect(fixture.nativeElement.querySelector('[aria-live]').textContent).toContain(
      'Ada Lovelace: request approved. Confirmation sent.',
    );
    expect(document.activeElement).toBe(fixture.nativeElement.querySelector('h1'));
  });

  it('shows the reminders to approve below the requests', async () => {
    const fixture = await render([
      {
        id: 'r-1',
        booking_id: 'k-9',
        pickup_at: '2026-12-05T15:00:00Z',
        recipient: 'ada@example.com',
        subject: 'Reminder: your ride on Sat 5 Dec 2026, 10:00 AM',
        body: 'Hi Ada.',
        created_at: '2026-12-04T15:00:00Z',
      },
    ]);
    load([]);
    await fixture.whenStable();

    const section: HTMLElement = fixture.nativeElement.querySelector('app-reminder-queue section');
    expect(section.querySelector('h2')!.textContent).toBe('Reminders to approve');
    expect(section.textContent).toContain('To ada@example.com');
    expect(fixture.nativeElement.textContent).toContain('No requests waiting');
  });

  it('offers a retry when the inbox cannot be loaded', async () => {
    const fixture = await render();
    http
      .expectOne('/v1/businesses/b-1/inbox')
      .flush(null, { status: 500, statusText: 'Server Error' });
    // forkJoin cancels the form request once the inbox fails.
    expect(http.expectOne('/v1/businesses/b-1/booking-form').cancelled).toBe(true);
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Could not load the inbox',
    );
    (fixture.nativeElement.querySelector('[role="alert"] button') as HTMLButtonElement).click();
    await fixture.whenStable();
    load([]);
  });
});
