import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { switchMap } from 'rxjs';
import { AuthService } from '../core/auth.service';
import { Booking, ViewState, localDateKey } from './booking';
import { BookingCard } from './booking-card';
import { BOOKINGS_LIMIT, BookingsApi } from './bookings-api';
import {
  Month,
  addMonths,
  dayTitle,
  monthGrid,
  monthOf,
  monthRange,
  monthTitle,
} from './calendar-month';
import { toViewState } from './load-state';

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

/** A month of bookings: days with rides are marked, and the chosen day's rides show below. */
@Component({
  selector: 'app-bookings-calendar',
  imports: [BookingCard, MatButtonModule, MatProgressSpinnerModule],
  templateUrl: './bookings-calendar.html',
  styleUrl: './bookings-calendar.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BookingsCalendar {
  private readonly api = inject(BookingsApi);
  protected readonly owner = inject(AuthService).owner;
  protected readonly weekdays = WEEKDAYS;
  protected readonly limit = BOOKINGS_LIMIT;

  // Days are the business's days, so a ride at 11pm in New York sits on that day
  // even when the phone is set to another timezone.
  protected readonly timeZone = computed(() => this.owner()!.timezone);
  protected readonly today = localDateKey(new Date().toISOString(), this.owner()!.timezone);

  protected readonly month = signal<Month>(monthOf(this.today));
  protected readonly selected = signal(this.today);
  private readonly reload = signal(0);

  protected readonly title = computed(() => monthTitle(this.month()));
  protected readonly grid = computed(() => monthGrid(this.month()));
  // Empty cells before day 1, so it sits under its weekday.
  protected readonly blanks = computed(() =>
    Array.from({ length: this.grid().leading }, (_, i) => i),
  );
  protected readonly selectedTitle = computed(() => dayTitle(this.selected()));

  protected readonly state = toSignal(
    toObservable(computed(() => ({ month: this.month(), reload: this.reload() }))).pipe(
      // switchMap: paging quickly through months cancels the older requests.
      switchMap(({ month }) =>
        toViewState(this.api.list(this.owner()!.business_id, monthRange(month))),
      ),
    ),
    { initialValue: { status: 'loading' } as ViewState<Booking[]> },
  );

  /** Bookings grouped by local day. Empty while loading. */
  protected readonly byDay = computed(() => {
    const state = this.state();
    const days = new Map<string, Booking[]>();
    if (state.status !== 'done') return days;
    for (const booking of state.value) {
      const key = localDateKey(booking.pickup_at, this.timeZone());
      days.set(key, [...(days.get(key) ?? []), booking]);
    }
    return days;
  });

  protected readonly selectedBookings = computed(() => this.byDay().get(this.selected()) ?? []);

  protected changeMonth(delta: number): void {
    const month = addMonths(this.month(), delta);
    this.month.set(month);
    // Keep today selected when paging back to it, otherwise start on the 1st.
    const current = monthOf(this.today);
    this.selected.set(
      current.year === month.year && current.month === month.month
        ? this.today
        : monthGrid(month).days[0].key,
    );
  }

  protected select(key: string): void {
    this.selected.set(key);
  }

  protected retry(): void {
    this.reload.update((n) => n + 1);
  }

  protected dayLabel(key: string, count: number): string {
    const rides = count === 0 ? 'no bookings' : count === 1 ? '1 booking' : `${count} bookings`;
    return `${dayTitle(key)}, ${rides}`;
  }
}
