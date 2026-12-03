import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { switchMap } from 'rxjs';
import { AuthService } from '../core/auth.service';
import { BookingMessage, ViewState, formatDateTime, readableKey } from './booking';
import { BookingsApi } from './bookings-api';
import { toViewState } from './load-state';

/** What was sent about a booking, and when: confirmations and driver details, newest first. */
@Component({
  selector: 'app-booking-messages',
  templateUrl: './booking-messages.html',
  styleUrl: './booking-messages.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BookingMessages {
  private readonly api = inject(BookingsApi);
  private readonly owner = inject(AuthService).owner;

  readonly bookingId = input.required<string>();
  /** Bump to load again, for example after an approval sent a confirmation. */
  readonly version = input(0);

  private readonly request = computed(() => ({ id: this.bookingId(), version: this.version() }));

  protected readonly state = toSignal(
    toObservable(this.request).pipe(
      switchMap(({ id }) => toViewState(this.api.messages(this.owner()!.business_id, id))),
    ),
    { initialValue: { status: 'loading' } as ViewState<BookingMessage[]> },
  );

  protected readonly rows = computed(() => {
    const state = this.state();
    if (state.status !== 'done') return [];
    const zone = this.owner()!.timezone;
    return state.value.map((message) => ({
      id: message.id,
      what: readableKey(message.type),
      to: `${message.channel === 'sms' ? 'Text' : 'Email'} to ${message.recipient}`,
      status: message.status,
      statusLabel: message.status === 'sent' ? 'Sent' : 'Not sent',
      when: formatDateTime(message.sent_at ?? message.created_at, zone),
    }));
  });
}
