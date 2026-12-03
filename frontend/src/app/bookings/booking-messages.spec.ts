import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { dashboardProviders } from '../testing/providers';
import { BookingMessage } from './booking';
import { BookingMessages } from './booking-messages';

const URL = '/v1/businesses/b-1/bookings/k-1/messages';

function aMessage(overrides: Partial<BookingMessage> = {}): BookingMessage {
  return {
    id: 'm-1',
    channel: 'email',
    recipient: 'ada@example.com',
    recipient_kind: 'customer',
    type: 'confirmation',
    status: 'sent',
    // 9:00 AM in New York
    sent_at: '2026-12-03T14:00:00Z',
    created_at: '2026-12-03T14:00:00Z',
    ...overrides,
  };
}

describe('BookingMessages', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<BookingMessages>;

  async function render() {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(BookingMessages);
    fixture.componentRef.setInput('bookingId', 'k-1');
    await fixture.whenStable();
  }

  function items(): string[] {
    const list = fixture.nativeElement.querySelector('[aria-label="Messages"]');
    // Each line of a message is its own element; read them as one sentence.
    return [...list.querySelectorAll('li')].map((li: HTMLElement) => {
      const parts = li.querySelectorAll('strong, .rd-tag, .detail');
      const texts = parts.length ? [...parts].map((part) => part.textContent) : [li.textContent];
      return texts.map((t) => t!.trim()).join(' ');
    });
  }

  afterEach(() => http.verify());

  it('lists what was sent, to whom and when, newest first as the API orders them', async () => {
    await render();
    http.expectOne(URL).flush([
      aMessage({
        id: 'm-2',
        channel: 'sms',
        recipient: '+1 555 0177',
        recipient_kind: 'driver',
        type: 'driver_assignment',
        status: 'failed',
        sent_at: null,
        created_at: '2026-12-03T15:30:00Z',
      }),
      aMessage(),
    ]);
    await fixture.whenStable();

    expect(items()).toEqual([
      'Driver assignment Not sent Text to +1 555 0177 Thu, Dec 3, 10:30 AM',
      'Confirmation Sent Email to ada@example.com Thu, Dec 3, 9:00 AM',
    ]);
  });

  it('shows a reminder waiting for approval and one the owner skipped', async () => {
    await render();
    http.expectOne(URL).flush([
      aMessage({
        id: 'm-3',
        type: 'reminder',
        status: 'pending',
        sent_at: null,
        created_at: '2026-12-04T14:00:00Z',
      }),
      aMessage({
        id: 'm-4',
        type: 'reminder',
        status: 'skipped',
        sent_at: null,
        created_at: '2026-12-03T16:00:00Z',
      }),
    ]);
    await fixture.whenStable();

    expect(items()).toEqual([
      'Reminder Waiting for approval Email to ada@example.com Fri, Dec 4, 9:00 AM',
      'Reminder Skipped Email to ada@example.com Thu, Dec 3, 11:00 AM',
    ]);
    // Neither is a failure, so neither wears the warning color.
    const tags = fixture.nativeElement.querySelectorAll('.rd-tag');
    expect([...tags].map((tag: HTMLElement) => tag.getAttribute('data-tone'))).toEqual([
      null,
      null,
    ]);
  });

  it('says when nothing has been sent', async () => {
    await render();
    http.expectOne(URL).flush([]);
    await fixture.whenStable();

    expect(items()).toEqual(['Nothing sent yet.']);
  });

  it('loads again when the version changes', async () => {
    await render();
    http.expectOne(URL).flush([]);
    fixture.componentRef.setInput('version', 1);
    await fixture.whenStable();

    http.expectOne(URL).flush([aMessage()]);
    await fixture.whenStable();
    expect(items()).toHaveLength(1);
  });

  it('says so when the messages cannot be loaded', async () => {
    await render();
    http.expectOne(URL).flush(null, { status: 500, statusText: 'Server Error' });
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'could not be loaded',
    );
  });
});
