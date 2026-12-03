import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  linkedSignal,
  signal,
  viewChild,
} from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { RouterLink } from '@angular/router';
import { catchError, of, switchMap } from 'rxjs';
import { BookingFormApi, optionLabel } from '../booking-form/booking-form-api';
import { Outcome, RequestActions, outcomeMessage } from '../inbox/request-actions';
import { AuthService } from '../core/auth.service';
import {
  Booking,
  FieldValue,
  SOURCE_LABELS,
  STATUS_LABELS,
  ViewState,
  customerName,
  formatDateTime,
  formatMoney,
  readableKey,
} from './booking';
import { BookingMessages } from './booking-messages';
import { BookingNotice } from './booking-notice';
import { BookingPayments } from './booking-payments';
import { BookingsApi } from './bookings-api';
import { DriverAssignment } from './driver-assignment';
import { toViewState } from './load-state';

/** Everything about one booking: what the customer sent, the quote, flags, driver and timestamps. */
@Component({
  selector: 'app-booking-detail',
  imports: [
    RouterLink,
    MatButtonModule,
    MatProgressSpinnerModule,
    DriverAssignment,
    BookingMessages,
    RequestActions,
    BookingPayments,
  ],
  templateUrl: './booking-detail.html',
  styleUrl: './booking-detail.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BookingDetail {
  private readonly api = inject(BookingsApi);
  private readonly forms = inject(BookingFormApi);
  private readonly injector = inject(Injector);
  private readonly heading = viewChild<ElementRef<HTMLElement>>('heading');
  protected readonly owner = inject(AuthService).owner;

  /** The booking id, from the route. */
  readonly id = input.required<string>();

  private readonly notices = inject(BookingNotice);
  /** A line from the screen that opened this one, such as the booking form. */
  protected readonly notice = computed(() => this.notices.for(this.id()));
  /** A line from an approve or decline on this screen. */
  private readonly actionNotice = signal<string | null>(null);
  /** Filled in once the booking shows, so the live region exists before its text. */
  protected readonly shownNotice = computed(() =>
    this.state().status === 'done' ? (this.actionNotice() ?? this.notice()) : null,
  );
  /** Bumped after an approval, so the messages list shows the confirmation it sent. */
  protected readonly messagesVersion = signal(0);

  constructor() {
    inject(DestroyRef).onDestroy(() => this.notices.clear());
  }

  private readonly loaded = toSignal(
    toObservable(this.id).pipe(
      switchMap((id) => toViewState(this.api.get(this.owner()!.business_id, id))),
    ),
    { initialValue: { status: 'loading' } as ViewState<Booking> },
  );
  /** The loaded booking, replaced by the saved one when its driver changes. */
  protected readonly state = linkedSignal(() => this.loaded());

  protected readonly view = computed(() => {
    const state = this.state();
    if (state.status !== 'done') return null;
    const booking = state.value;
    const zone = this.owner()!.timezone;
    const when = (iso: string | null) => (iso ? formatDateTime(iso, zone) : 'Not yet');
    const form = this.form();
    const selects = new Set(form?.fields.filter((f) => f.type === 'select').map((f) => f.key));
    return {
      id: booking.id,
      name: customerName(booking),
      status: booking.status,
      statusLabel: STATUS_LABELS[booking.status],
      source: SOURCE_LABELS[booking.source],
      needsDriver: booking.needs_driver,
      pickupAt: formatDateTime(booking.pickup_at, zone),
      fields: Object.entries(booking.fields)
        .filter(([, value]) => value !== null && value !== '')
        .map(([key, value]) => ({
          key,
          label: readableKey(key),
          // The typed pickup time has no zone, so show the saved instant instead.
          value:
            key === 'pickup_at'
              ? formatDateTime(booking.pickup_at, zone)
              : form && selects.has(key)
                ? optionLabel(form, key, String(value))
                : show(value),
        })),
      quote: booking.quote && {
        lines: booking.quote.lines.map((line) => ({
          label: line.label,
          amount: formatMoney(line.amount, booking.quote!.currency),
        })),
        total: formatMoney(booking.quote.total, booking.quote.currency),
      },
      // The owner's own price wins over the quote.
      ownerPrice: booking.owner_price && formatMoney(booking.owner_price, booking.currency),
      flags: booking.flags.map((flag) => ({ ...flag, label: readableKey(flag.key) })),
      timeline: [
        { label: 'Received', value: when(booking.created_at) },
        { label: 'First reply', value: when(booking.first_response_at) },
        { label: 'Approved', value: when(booking.approved_at) },
      ],
    };
  });

  private readonly requested = computed(() => {
    const state = this.state();
    return state.status === 'done' && state.value.status === 'requested';
  });

  /**
   * The business's booking form: the labels of select options (a vehicle class
   * reads "Luxury SUV", not "suv"), and the fields for editing a request. Until
   * it loads, or if it fails, values show as stored.
   */
  private readonly form = toSignal(
    this.forms.form(this.owner()!.business_id).pipe(catchError(() => of(null))),
    { initialValue: null },
  );

  /** The fields for editing a request before approval. */
  protected readonly formFields = computed(() =>
    this.requested() ? (this.form()?.fields ?? null) : null,
  );

  protected driverChanged(booking: Booking): void {
    this.state.set({ status: 'done', value: booking });
  }

  protected requestHandled(outcome: Outcome): void {
    this.state.set({ status: 'done', value: outcome.booking });
    this.actionNotice.set(outcomeMessage(customerName(outcome.booking), outcome));
    this.messagesVersion.update((n) => n + 1);
    // The actions that had focus are gone; move it to the top of the booking.
    afterNextRender(() => this.heading()?.nativeElement.focus(), { injector: this.injector });
  }
}

function show(value: FieldValue): string {
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  return String(value);
}
