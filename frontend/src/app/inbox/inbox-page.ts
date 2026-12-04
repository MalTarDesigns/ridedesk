import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { catchError, forkJoin, map, of, switchMap } from 'rxjs';
import { BookingFormApi, FormField } from '../booking-form/booking-form-api';
import { ViewState, customerName } from '../bookings/booking';
import { toViewState } from '../bookings/load-state';
import { AuthService } from '../core/auth.service';
import { InboxApi, InboxItem } from './inbox-api';
import { ReminderQueue } from '../reminders/reminder-queue';
import { RequestCard } from './request-card';
import { Outcome, outcomeMessage } from './request-actions';

interface Inbox {
  requests: InboxItem[];
  /** The business's booking form for edits, or null when it could not load (Edit waits). */
  form: FormField[] | null;
}

/** Online requests waiting for the owner, soonest pickup first, then the reminders to approve. */
@Component({
  selector: 'app-inbox-page',
  imports: [RequestCard, ReminderQueue, MatButtonModule, MatProgressSpinnerModule],
  templateUrl: './inbox-page.html',
  styleUrl: './inbox-page.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class InboxPage {
  private readonly api = inject(InboxApi);
  private readonly forms = inject(BookingFormApi);
  // The route guard only lets a logged-in owner in, so the owner is set here.
  protected readonly owner = inject(AuthService).owner;
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');

  // Bumped by "Try again"; switchMap drops a request still in flight.
  private readonly reload = signal(0);
  // Requests handled on this screen. They leave the list without a reload.
  private readonly handled = signal<ReadonlySet<string>>(new Set());
  protected readonly announcement = signal('');

  protected readonly state = toSignal(
    toObservable(this.reload).pipe(
      switchMap(() => {
        const businessId = this.owner()!.business_id;
        return toViewState(
          forkJoin({
            requests: this.api.list(businessId),
            form: this.forms.form(businessId).pipe(
              map((form) => form.fields),
              catchError(() => of(null)),
            ),
          }),
        );
      }),
    ),
    { initialValue: { status: 'loading' } as ViewState<Inbox> },
  );

  protected readonly requests = computed(() => {
    const state = this.state();
    if (state.status !== 'done') return [];
    const handled = this.handled();
    return state.value.requests.filter((request) => !handled.has(request.id));
  });

  protected retry(): void {
    this.handled.set(new Set());
    this.reload.update((n) => n + 1);
  }

  protected onHandled(outcome: Outcome): void {
    const { booking } = outcome;
    this.handled.update((ids) => new Set([...ids, booking.id]));
    this.announcement.set(outcomeMessage(customerName(booking), outcome));
    // The card that had focus is gone, so focus moves to the top of the list.
    this.heading().nativeElement.focus();
  }
}
