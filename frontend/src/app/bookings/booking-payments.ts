import { HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  signal,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toObservable, toSignal } from '@angular/core/rxjs-interop';
import {
  FormGroupDirective,
  NonNullableFormBuilder,
  ReactiveFormsModule,
  Validators,
} from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { switchMap, tap } from 'rxjs';
import { AuthService } from '../core/auth.service';
import { ViewState, formatDateTime, formatMoney } from './booking';
import { toViewState } from './load-state';
import { PAYMENT_STATUS_LABELS, PaymentKind, PaymentSummary } from './payment';
import { PaymentsApi } from './payments-api';

/** Up to two decimal places, more than zero, the same rule as the API. */
const AMOUNT = /^(?=.*[1-9])\d{1,8}(\.\d{1,2})?$/;

/**
 * A booking's payment status, what was paid, and the owner's "mark paid" form.
 *
 * The form opens filled in with the balance and the first enabled method, so
 * recording a payment the usual way is one tap.
 */
@Component({
  selector: 'app-booking-payments',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatButtonToggleModule,
    MatFormFieldModule,
    MatInputModule,
    MatProgressSpinnerModule,
  ],
  templateUrl: './booking-payments.html',
  styleUrl: './booking-payments.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BookingPayments {
  private readonly api = inject(PaymentsApi);
  private readonly owner = inject(AuthService).owner;

  readonly bookingId = input.required<string>();

  /** The summary the last save returned, newer than the loaded one. */
  private readonly saved = signal<PaymentSummary | null>(null);
  private readonly loaded = toSignal(
    toObservable(this.bookingId).pipe(
      tap(() => this.saved.set(null)),
      switchMap((id) => toViewState(this.api.get(this.owner()!.business_id, id))),
      // A newly loaded summary fills the form with its defaults.
      tap((state) => {
        if (state.status === 'done') this.fillDefaults(state.value, 'payment');
      }),
    ),
    { initialValue: { status: 'loading' } as ViewState<PaymentSummary> },
  );
  protected readonly state = computed<ViewState<PaymentSummary>>(() => {
    const saved = this.saved();
    return saved ? { status: 'done', value: saved } : this.loaded();
  });

  protected readonly form = inject(NonNullableFormBuilder).group({
    kind: ['payment' as PaymentKind],
    method: ['', Validators.required],
    amount: ['', [Validators.required, Validators.pattern(AMOUNT)]],
    note: ['', Validators.maxLength(500)],
  });
  private readonly formDirective = viewChild(FormGroupDirective);
  /** The last body sent and its key: sending the same body again reuses the key. */
  private lastAttempt: { body: string; key: string } | null = null;
  private readonly amount = toSignal(this.form.controls.amount.valueChanges, {
    initialValue: this.form.controls.amount.value,
  });
  protected readonly submitting = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly announcement = signal('');
  private readonly kind = toSignal(this.form.controls.kind.valueChanges, {
    initialValue: this.form.controls.kind.value,
  });
  protected readonly isRefund = computed(() => this.kind() === 'refund');

  protected readonly view = computed(() => {
    const state = this.state();
    if (state.status !== 'done') return null;
    const summary = state.value;
    const money = (amount: string) => formatMoney(amount, summary.currency);
    const enabled = summary.methods.filter((method) => method.enabled);
    const balance = summary.balance;
    const amount = this.amount();
    const over =
      !this.isRefund() &&
      balance !== null &&
      AMOUNT.test(amount) &&
      Number(amount) > Number(balance);
    return {
      status: summary.status,
      statusLabel: PAYMENT_STATUS_LABELS[summary.status],
      total: summary.total === null ? 'No price yet' : money(summary.total),
      paid: money(summary.paid),
      balance: balance === null ? null : money(balance),
      deposit: summary.deposit === null ? null : money(summary.deposit),
      refunded: Number(summary.refunded) > 0 ? money(summary.refunded) : null,
      credit: summary.credit === null ? null : money(summary.credit),
      overBalance:
        over && balance !== null
          ? `More than the ${money(balance)} balance. The extra shows as credit.`
          : null,
      canRefund: Number(summary.paid) > 0,
      // A method turned off since can still be picked when none is on.
      methods: enabled.length ? enabled : summary.methods,
      payments: summary.payments.map((payment) => ({
        ...payment,
        label: payment.kind === 'refund' ? `Refund (${payment.method_name})` : payment.method_name,
        amount: (payment.kind === 'refund' ? '-' : '') + money(payment.amount),
        when: formatDateTime(payment.created_at, this.owner()!.timezone),
      })),
    };
  });

  constructor() {
    // Switching between payment and refund suggests the matching amount.
    this.form.controls.kind.valueChanges.pipe(takeUntilDestroyed()).subscribe((kind) => {
      const state = this.state();
      if (state.status === 'done') this.form.controls.amount.setValue(suggested(state.value, kind));
    });
  }

  protected submit(): void {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    if (this.submitting()) return;
    this.submitting.set(true);
    this.error.set(null);
    this.announcement.set('');
    const { kind, method, amount, note } = this.form.getRawValue();
    const body = { kind, method, amount, note: note.trim() || null };
    this.api
      .record(this.owner()!.business_id, this.bookingId(), {
        ...body,
        idempotency_key: this.keyFor(JSON.stringify(body)),
      })
      .subscribe({
        next: (summary) => {
          this.submitting.set(false);
          this.saved.set(summary);
          this.fillDefaults(summary, 'payment');
          const what = kind === 'refund' ? 'Refund' : 'Payment';
          this.announcement.set(
            `${what} of ${formatMoney(amount, summary.currency)} recorded. ` +
              `Now ${PAYMENT_STATUS_LABELS[summary.status].toLowerCase()}.`,
          );
        },
        error: (error: unknown) => {
          if (!isLost(error)) {
            this.submitting.set(false);
            this.error.set(saveError(error));
            return;
          }
          // The payment may have landed. Show what is recorded before offering a
          // retry, which reuses the key, so the server records it at most once.
          this.api.get(this.owner()!.business_id, this.bookingId()).subscribe({
            next: (summary) => this.saved.set(summary),
            error: () => undefined,
            complete: () => this.offerRetry(),
          });
        },
      });
  }

  private offerRetry(): void {
    this.submitting.set(false);
    this.error.set(
      'The connection dropped before RideDesk answered. Check what is recorded above, then ' +
        'tap again if it is missing: it will not be recorded twice.',
    );
  }

  /** The same key for the same body sent again, a new one for anything else. */
  private keyFor(body: string): string {
    if (this.lastAttempt?.body !== body) this.lastAttempt = { body, key: crypto.randomUUID() };
    return this.lastAttempt.key;
  }

  private fillDefaults(summary: PaymentSummary, kind: PaymentKind): void {
    this.lastAttempt = null;
    const method = summary.methods.find((m) => m.enabled) ?? summary.methods[0];
    const values = { kind, method: method?.key ?? '', amount: suggested(summary, kind), note: '' };
    // Through the directive, so the last submit no longer shows errors on the fresh form.
    const directive = this.formDirective();
    if (directive) directive.resetForm(values);
    else this.form.reset(values);
  }
}

/** The balance for a payment, or what was paid for a refund. Blank when there is nothing. */
function suggested(summary: PaymentSummary, kind: PaymentKind): string {
  const amount = kind === 'refund' ? summary.paid : summary.balance;
  return amount !== null && Number(amount) > 0 ? amount : '';
}

/** No answer at all, or a server failure: the payment may or may not be saved. */
function isLost(error: unknown): boolean {
  return error instanceof HttpErrorResponse && (error.status === 0 || error.status >= 500);
}

function saveError(error: unknown): string {
  if (error instanceof HttpErrorResponse) {
    if (error.status === HttpStatusCode.UnprocessableEntity) {
      const detail = error.error?.detail;
      const message = Array.isArray(detail) ? detail[0]?.msg : null;
      if (typeof message === 'string') return `Not saved: ${message}.`;
    }
    if (error.status === HttpStatusCode.Unauthorized) {
      return 'Your session has ended. Log in again, then try once more.';
    }
  }
  return 'Could not save the payment. Check your connection and try again.';
}
