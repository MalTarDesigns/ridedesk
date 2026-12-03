import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { aPaymentSummary } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { BookingPayments } from './booking-payments';
import { PaymentSummary } from './payment';

const URL = '/v1/businesses/b-1/bookings/k-1/payments';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

describe('BookingPayments', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<BookingPayments>;

  async function render(summary: PaymentSummary = aPaymentSummary()) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(BookingPayments);
    fixture.componentRef.setInput('bookingId', 'k-1');
    await fixture.whenStable();
    http.expectOne(URL).flush(summary);
    await fixture.whenStable();
  }

  const el = () => fixture.nativeElement as HTMLElement;
  const text = () => el().textContent ?? '';
  const input = (name: string) =>
    el().querySelector<HTMLInputElement>(`input[formcontrolname="${name}"]`)!;
  const toggle = (label: string) =>
    [...el().querySelectorAll<HTMLButtonElement>('mat-button-toggle button')].find(
      (button) => button.textContent?.trim() === label,
    );
  const pressed = (label: string) => toggle(label)?.getAttribute('aria-checked') === 'true';
  const submit = () => el().querySelector<HTMLButtonElement>('button[type="submit"]')!;

  async function type(name: string, value: string) {
    input(name).value = value;
    input(name).dispatchEvent(new Event('input'));
    await fixture.whenStable();
  }

  afterEach(() => http.verify());

  it('shows the status and totals, with the form filled in for a one-tap payment', async () => {
    await render();

    expect(el().querySelector('.rd-tag')!.textContent).toContain('Unpaid');
    expect(text()).toContain('Balance');
    expect(text()).toContain('$180.00');
    expect(input('amount').value).toBe('180.00');
    expect(pressed('Zelle')).toBe(true);
    // Only enabled methods are offered, and there is nothing to refund yet.
    expect(toggle('Check')).toBeUndefined();
    expect(toggle('Refund given')).toBeUndefined();
    expect(submit().textContent).toContain('Mark paid');
  });

  it('records the payment in one tap and shows the new status', async () => {
    await render();

    submit().click();
    const request = http.expectOne({ url: URL, method: 'POST' });
    expect(request.request.body).toEqual({
      kind: 'payment',
      method: 'zelle',
      amount: '180.00',
      note: null,
      idempotency_key: expect.stringMatching(UUID),
    });
    request.flush(
      aPaymentSummary({
        status: 'paid_in_full',
        paid: '180.00',
        balance: '0.00',
        payments: [
          {
            id: 'p-1',
            kind: 'payment',
            method: 'zelle',
            method_name: 'Zelle',
            amount: '180.00',
            currency: 'USD',
            note: null,
            created_at: '2026-12-03T14:15:00Z',
          },
        ],
      }),
    );
    await fixture.whenStable();

    expect(el().querySelector('.rd-tag')!.textContent).toContain('Paid in full');
    expect(el().querySelector('[role="status"]')!.textContent).toContain(
      'Payment of $180.00 recorded. Now paid in full.',
    );
    expect(el().querySelector('.history')!.textContent).toContain('Zelle');
    expect(el().querySelector('.history')!.textContent).toContain('Thu, Dec 3, 9:15 AM');
    // Nothing is left to pay, so the amount is blank for the next entry, with no error yet.
    expect(input('amount').value).toBe('');
    expect(el().querySelector('mat-error')).toBeNull();
  });

  it('takes a part payment by another method with a note', async () => {
    await render();

    toggle('Cash')!.click();
    await type('amount', '45.5');
    await type('note', '  deposit at pickup ');
    submit().click();

    expect(http.expectOne({ url: URL, method: 'POST' }).request.body).toEqual({
      kind: 'payment',
      method: 'cash',
      amount: '45.5',
      note: 'deposit at pickup',
      idempotency_key: expect.stringMatching(UUID),
    });
  });

  it('offers a refund of what was paid once something is paid', async () => {
    await render(aPaymentSummary({ status: 'deposit_paid', paid: '50.00', balance: '130.00' }));

    toggle('Refund given')!.click();
    await fixture.whenStable();

    expect(input('amount').value).toBe('50.00');
    expect(submit().textContent).toContain('Record refund');
    submit().click();
    expect(http.expectOne({ url: URL, method: 'POST' }).request.body).toMatchObject({
      kind: 'refund',
      amount: '50.00',
    });
  });

  it('does not send an amount it cannot read', async () => {
    await render();

    await type('amount', '12.345');
    submit().click();
    await fixture.whenStable();

    expect(text()).toContain('Enter an amount like 36 or 36.50.');
    http.expectNone({ url: URL, method: 'POST' });
  });

  it('shows the reason when the API refuses the payment', async () => {
    await render();

    submit().click();
    http.expectOne({ url: URL, method: 'POST' }).flush(
      {
        detail: [{ loc: ['body', 'amount'], msg: 'a refund cannot be more than the 0.00 paid' }],
      },
      { status: 422, statusText: 'Unprocessable Content' },
    );
    await fixture.whenStable();

    expect(el().querySelector('[role="alert"]')!.textContent).toContain(
      'Not saved: a refund cannot be more than the 0.00 paid.',
    );
    expect(submit().disabled).toBe(false);
  });

  it('says so when no payment method is set up', async () => {
    await render(aPaymentSummary({ methods: [] }));

    expect(text()).toContain('No payment methods are set up.');
    expect(el().querySelector('form')).toBeNull();
  });

  it('says so when the payments cannot be loaded', async () => {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(BookingPayments);
    fixture.componentRef.setInput('bookingId', 'k-1');
    await fixture.whenStable();
    http.expectOne(URL).flush(null, { status: 500, statusText: 'Server Error' });
    await fixture.whenStable();

    expect(el().querySelector('[role="alert"]')!.textContent).toContain(
      'Payments could not be loaded',
    );
  });
  it('retries a lost save with the same key, after reloading what is recorded', async () => {
    await render();

    submit().click();
    const first = http.expectOne({ url: URL, method: 'POST' });
    const key = first.request.body.idempotency_key;
    first.error(new ProgressEvent('error'), { status: 0, statusText: 'Unknown Error' });
    // The reload shows the payment landed after all; the button waits for it.
    const reload = http.expectOne({ url: URL, method: 'GET' });
    await fixture.whenStable();
    expect(submit().disabled).toBe(true);
    reload.flush(aPaymentSummary({ status: 'paid_in_full', paid: '180.00', balance: '0.00' }));
    await fixture.whenStable();

    expect(el().querySelector('[role="alert"]')!.textContent).toContain(
      'it will not be recorded twice',
    );
    expect(el().querySelector('.rd-tag')!.textContent).toContain('Paid in full');
    // The form keeps what was sent, so tapping again is the same submission.
    expect(input('amount').value).toBe('180.00');
    expect(submit().disabled).toBe(false);
    submit().click();
    expect(http.expectOne({ url: URL, method: 'POST' }).request.body.idempotency_key).toBe(key);
  });

  it('uses a new key once the form is changed, or after a save', async () => {
    await render();

    submit().click();
    const first = http.expectOne({ url: URL, method: 'POST' });
    const key = first.request.body.idempotency_key;
    first.error(new ProgressEvent('error'), { status: 0, statusText: 'Unknown Error' });
    http.expectOne({ url: URL, method: 'GET' }).flush(aPaymentSummary());
    await fixture.whenStable();
    await type('amount', '100');
    submit().click();
    const changed = http.expectOne({ url: URL, method: 'POST' });
    const changedKey = changed.request.body.idempotency_key;
    changed.flush(aPaymentSummary({ status: 'deposit_paid', paid: '100.00', balance: '80.00' }));
    await fixture.whenStable();
    submit().click();
    const next = http.expectOne({ url: URL, method: 'POST' }).request.body.idempotency_key;

    expect(changedKey).not.toBe(key);
    expect(next).not.toBe(changedKey);
  });

  it('warns, without blocking, when the amount is above the balance', async () => {
    await render(aPaymentSummary({ status: 'part_paid', paid: '30.00', balance: '150.00' }));

    expect(el().querySelector('.rd-tag')!.textContent).toContain('Part paid');
    expect(text()).not.toContain('more than the');
    await type('amount', '160');

    expect(text()).toContain('More than the $150.00 balance. The extra shows as credit.');
    expect(submit().disabled).toBe(false);
  });

  it('shows what was refunded and any credit', async () => {
    await render(
      aPaymentSummary({
        status: 'paid_in_full',
        paid: '200.00',
        balance: '0.00',
        refunded: '20.00',
        credit: '20.00',
      }),
    );

    const rows = el().querySelector('dl')!.textContent!;
    expect(rows).toContain('Refunded$20.00');
    expect(rows).toContain('Credit (paid above the total)$20.00');
    expect(rows).toContain('Deposit$45.00');
  });
});
