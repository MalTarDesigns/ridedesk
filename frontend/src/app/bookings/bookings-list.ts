import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { ActivatedRoute, Router } from '@angular/router';
import { switchMap } from 'rxjs';
import { QuickAdd } from '../booking-form/quick-add';
import { AuthService } from '../core/auth.service';
import { BookingCard } from './booking-card';
import { ViewState, Booking } from './booking';
import { BOOKINGS_LIMIT, BookingsApi } from './bookings-api';
import { toViewState } from './load-state';

/** Upcoming bookings, soonest pickup first, optionally only those with no driver. */
@Component({
  selector: 'app-bookings-list',
  imports: [
    BookingCard,
    MatButtonModule,
    MatButtonToggleModule,
    MatProgressSpinnerModule,
    QuickAdd,
  ],
  templateUrl: './bookings-list.html',
  styleUrl: './bookings-list.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BookingsList {
  private readonly api = inject(BookingsApi);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  // The route guard only lets a logged-in owner in, so the owner is set here.
  protected readonly owner = inject(AuthService).owner;

  protected readonly limit = BOOKINGS_LIMIT;

  /**
   * `?unassigned=true`, bound by the router. The filter lives in the URL so
   * coming back from a booking keeps it.
   */
  readonly unassigned = input<string>();
  protected readonly onlyUnassigned = computed(() => this.unassigned() === 'true');

  // Bumped by "Try again"; switchMap drops a request still in flight.
  private readonly reload = signal(0);
  private readonly query = computed(() => ({
    unassigned: this.onlyUnassigned(),
    attempt: this.reload(),
  }));

  protected readonly state = toSignal(
    toObservable(this.query).pipe(
      switchMap(({ unassigned }) =>
        toViewState(this.api.list(this.owner()!.business_id, { start: new Date(), unassigned })),
      ),
    ),
    { initialValue: { status: 'loading' } as ViewState<Booking[]> },
  );

  protected retry(): void {
    this.reload.update((n) => n + 1);
  }

  protected showUnassigned(only: boolean): void {
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { unassigned: only ? 'true' : null },
      replaceUrl: true,
    });
  }
}
