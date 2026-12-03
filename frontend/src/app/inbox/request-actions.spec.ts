import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { aBooking } from '../testing/fixtures';
import { FORM_FIELDS, anApproved } from '../testing/inbox-fixtures';
import { dashboardProviders } from '../testing/providers';
import { Outcome, RequestActions, outcomeMessage } from './request-actions';

const APPROVE = '/v1/businesses/b-1/bookings/k-1/approve';
const DECLINE = '/v1/businesses/b-1/bookings/k-1/decline';

describe('RequestActions', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<RequestActions>;
  let outcomes: Outcome[];

  async function render(formFields: typeof FORM_FIELDS | null = FORM_FIELDS) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(RequestActions);
    fixture.componentRef.setInput('booking', aBooking());
    fixture.componentRef.setInput('formFields', formFields);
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

  it('approves the request as sent', async () => {
    await render();

    await click('Approve');
    const request = http.expectOne(APPROVE);
    expect(request.request.body).toEqual({});
    expect(button('Approve').disabled).toBe(true);
    request.flush(anApproved());

    expect(outcomes).toEqual([{ action: 'approved', booking: anApproved() }]);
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
    request.flush(anApproved());
    expect(outcomes[0].action).toBe('approved');
  });

  it('waits for the booking form before it offers Edit', async () => {
    await render(null);

    expect(button('Edit').disabled).toBe(true);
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

  it('sends one approval when Approve is tapped twice before the screen updates', async () => {
    await render();

    button('Approve').click();
    button('Approve').click();

    http.expectOne(APPROVE).flush(anApproved());
    expect(outcomes).toHaveLength(1);
  });

  it('moves focus to the edit form, and back to Edit on cancel', async () => {
    await render();

    await click('Edit');
    expect(document.activeElement).toBe(fixture.nativeElement.querySelector('#k-1-edit'));

    await click('Cancel');
    expect(document.activeElement).toBe(button('Edit'));
  });

  it('moves focus to the decline question, and back to Decline on keep', async () => {
    await render();

    await click('Decline');
    expect(document.activeElement).toBe(fixture.nativeElement.querySelector('#k-1-decline'));

    await click('Keep it');
    expect(document.activeElement).toBe(button('Decline'));
  });
});

describe('outcomeMessage', () => {
  it('says whether the confirmation went out', () => {
    expect(outcomeMessage('Ada', { action: 'approved', booking: anApproved() })).toBe(
      'Ada: request approved. Confirmation sent.',
    );
    const unsent = anApproved({}, { sent: false, problem: 'the booking has no customer email' });
    expect(outcomeMessage('Ada', { action: 'approved', booking: unsent })).toBe(
      'Ada: request approved. The confirmation was not sent: the booking has no customer email.',
    );
    expect(outcomeMessage('Ada', { action: 'declined', booking: aBooking() })).toBe(
      'Ada: request declined. Nothing was sent.',
    );
  });
});
