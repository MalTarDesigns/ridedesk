import { Clipboard } from '@angular/cdk/clipboard';
import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { aBooking } from '../testing/fixtures';
import { FORM_FIELDS, anInboxItem } from '../testing/inbox-fixtures';
import { dashboardProviders } from '../testing/providers';
import { InboxItem } from './inbox-api';
import { Outcome, RequestCard } from './request-card';

const APPROVE = '/v1/businesses/b-1/bookings/k-1/approve';
const DECLINE = '/v1/businesses/b-1/bookings/k-1/decline';

describe('RequestCard', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<RequestCard>;
  let outcomes: Outcome[];
  let copied: string[];

  async function render(request: InboxItem = anInboxItem()) {
    copied = [];
    TestBed.configureTestingModule({
      providers: [
        ...dashboardProviders(),
        { provide: Clipboard, useValue: { copy: (text: string) => copied.push(text) > 0 } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(RequestCard);
    fixture.componentRef.setInput('request', request);
    fixture.componentRef.setInput('formFields', FORM_FIELDS);
    fixture.componentRef.setInput('businessId', 'b-1');
    fixture.componentRef.setInput('timeZone', 'America/New_York');
    outcomes = [];
    fixture.componentInstance.handled.subscribe((outcome) => outcomes.push(outcome));
    await fixture.whenStable();
  }

  function text(): string {
    return fixture.nativeElement.textContent;
  }

  function button(label: string): HTMLButtonElement {
    const found = [...fixture.nativeElement.querySelectorAll('button')].find(
      (b: HTMLButtonElement) => b.textContent?.trim() === label,
    );
    if (!found) throw new Error(`no button "${label}"`);
    return found;
  }

  async function click(label: string) {
    button(label).click();
    await fixture.whenStable();
  }

  function input(key: string): HTMLInputElement {
    return fixture.nativeElement.querySelector(`#k-1-field-${key}`);
  }

  afterEach(() => http.verify());

  it('shows the flags, the quote and the confirmation the customer would get', async () => {
    await render();

    expect(fixture.nativeElement.querySelector('h2').textContent).toContain('Ada Lovelace');
    expect(text()).toContain('$180.00');
    expect(text()).toContain('Sat, Dec 5, 10:00 AM');
    expect(text()).toContain('8 passengers (flagged at 7 or more)');
    expect(text()).toContain('Confirmation sent on approval');
    expect(text()).toContain('Estimated total: USD 180.00');
    expect(text()).not.toContain('AI draft reply');
  });

  it('shows an AI draft and flags as suggestions, and sends nothing by itself', async () => {
    await render(
      anInboxItem({
        ai_suggestion: {
          status: 'ready',
          reply: 'Happy to help. Will you bring golf bags?',
          flags: [{ key: 'special_request', reason: 'Mentions golf bags' }],
        },
      }),
    );

    expect(text()).toContain('Suggestion');
    expect(text()).toContain('Not sent.');
    expect(text()).toContain('Will you bring golf bags?');
    expect(text()).toContain('Suggested flags (not applied)');
    expect(text()).toContain('Special request');
    // The real flags list still holds only the rule-based flag.
    const flags = fixture.nativeElement.querySelector('[aria-label="Needs a look"]');
    expect(flags.querySelectorAll('li').length).toBe(1);

    await click('Copy draft');
    expect(copied).toEqual(['Happy to help. Will you bring golf bags?']);
    expect(text()).toContain('Draft copied');
    // Showing and copying the draft made no request: http.verify() in afterEach.
  });

  it('says when the AI draft is not available', async () => {
    await render(anInboxItem({ ai_suggestion: { status: 'unavailable', reply: null, flags: [] } }));

    expect(text()).toContain('No AI draft this time');
    expect(() => button('Copy draft')).toThrow();
  });

  it('approves the request as sent', async () => {
    await render();

    await click('Approve');
    const request = http.expectOne(APPROVE);
    expect(request.request.body).toEqual({});
    expect(button('Approve').disabled).toBe(true);
    request.flush(aBooking({ status: 'confirmed' }));

    expect(outcomes).toEqual([{ action: 'approved', booking: aBooking({ status: 'confirmed' }) }]);
  });

  it('explains a time taken since the request, and lets the owner try something else', async () => {
    await render();

    await click('Approve');
    http
      .expectOne(APPROVE)
      .flush(
        { detail: 'That time is no longer available' },
        { status: 409, statusText: 'Conflict' },
      );
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'That time is no longer free',
    );
    expect(button('Edit').disabled).toBe(false);
    expect(outcomes).toEqual([]);
  });

  it('edits the request, then approves it with the edited fields', async () => {
    await render();

    await click('Edit');
    expect(input('name').value).toBe('Ada Lovelace');
    expect(input('pickup_at').value).toBe('2026-12-05T10:00');
    expect(input('passengers').value).toBe('8');
    input('passengers').value = '3';
    input('passengers').dispatchEvent(new Event('input'));
    await click('Save and approve');

    const request = http.expectOne(APPROVE);
    expect(request.request.body).toEqual({
      fields: {
        name: 'Ada Lovelace',
        pickup: '350 5th Ave',
        pickup_at: '2026-12-05T10:00',
        passengers: 3,
        vehicle_class: null,
        notes: null,
      },
    });
    request.flush(aBooking({ status: 'confirmed' }));
    expect(outcomes[0].action).toBe('approved');
  });

  it('does not send an edit with a required field left empty', async () => {
    await render();
    await click('Edit');

    input('name').value = '';
    input('name').dispatchEvent(new Event('input'));
    await click('Save and approve');

    expect(text()).toContain('This field is required');
    // No request was sent: http.verify() in afterEach.
  });

  it('shows the server’s problem next to the field it names', async () => {
    await render();
    await click('Edit');

    await click('Save and approve');
    http
      .expectOne(APPROVE)
      .flush(
        { detail: [{ loc: ['body', 'fields', 'pickup_at'], msg: 'choose a time in the future' }] },
        { status: 422, statusText: 'Unprocessable Content' },
      );
    await fixture.whenStable();

    expect(text()).toContain('Some fields need a fix before approving.');
    expect(text()).toContain('Choose a time in the future');
  });

  it('asks before declining, and sends the decline only when confirmed', async () => {
    await render();

    await click('Decline');
    expect(text()).toContain('Nothing is sent to the customer');
    await click('Keep it');
    expect(() => button('Yes, decline')).toThrow();

    await click('Decline');
    await click('Yes, decline');
    http.expectOne(DECLINE).flush(aBooking({ status: 'declined' }));

    expect(outcomes).toEqual([{ action: 'declined', booking: aBooking({ status: 'declined' }) }]);
  });
});
