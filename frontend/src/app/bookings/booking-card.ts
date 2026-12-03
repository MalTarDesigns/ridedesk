import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import {
  Booking,
  SOURCE_LABELS,
  STATUS_LABELS,
  customerName,
  formatDateTime,
  formatMoney,
  formatTime,
  pickupPlace,
  readableKey,
} from './booking';

/** One booking as a tappable summary, used by the list and the calendar. */
@Component({
  selector: 'app-booking-card',
  imports: [RouterLink],
  templateUrl: './booking-card.html',
  styleUrl: './booking-card.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BookingCard {
  readonly booking = input.required<Booking>();
  readonly timeZone = input.required<string>();
  /** The calendar already names the day, so it shows the time only. */
  readonly timeOnly = input(false);

  protected readonly label = readableKey;

  protected readonly view = computed(() => {
    const booking = this.booking();
    const zone = this.timeZone();
    return {
      name: customerName(booking),
      when: this.timeOnly()
        ? formatTime(booking.pickup_at, zone)
        : formatDateTime(booking.pickup_at, zone),
      pickup: pickupPlace(booking),
      status: STATUS_LABELS[booking.status],
      source: SOURCE_LABELS[booking.source],
      total: booking.quote ? formatMoney(booking.quote.total, booking.quote.currency) : null,
    };
  });
}
