import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { switchMap } from 'rxjs';
import { QuickAdd } from '../booking-form/quick-add';
import { AuthService } from '../core/auth.service';
import { BookingCard } from './booking-card';
import { ViewState, Booking } from './booking';
import { BOOKINGS_LIMIT, BookingsApi } from './bookings-api';
import { toViewState } from './load-state';

/** Upcoming bookings, soonest pickup first. */
@Component({
  selector: 'app-bookings-list',
  imports: [BookingCard, MatButtonModule, MatProgressSpinnerModule, QuickAdd],
  templateUrl: './bookings-list.html',
  styleUrl: './bookings-list.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BookingsList {
  private readonly api = inject(BookingsApi);
  // The route guard only lets a logged-in owner in, so the owner is set here.
  protected readonly owner = inject(AuthService).owner;

  protected readonly limit = BOOKINGS_LIMIT;

  // Bumped by "Try again"; switchMap drops a request still in flight.
  private readonly reload = signal(0);

  protected readonly state = toSignal(
    toObservable(this.reload).pipe(
      switchMap(() => toViewState(this.api.list(this.owner()!.business_id, { start: new Date() }))),
    ),
    { initialValue: { status: 'loading' } as ViewState<Booking[]> },
  );

  protected retry(): void {
    this.reload.update((n) => n + 1);
  }
}
