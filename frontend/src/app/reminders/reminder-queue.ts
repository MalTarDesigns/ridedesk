import { HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { switchMap } from 'rxjs';
import { ViewState, formatDateTime } from '../bookings/booking';
import { toViewState } from '../bookings/load-state';
import { AuthService } from '../core/auth.service';
import { Reminder, ReminderOutcome, RemindersApi } from './reminders-api';

type Action = 'approve' | 'skip';

// The API's 409 for a reminder already sent or skipped, which leaves the list.
const ALREADY_HANDLED = /already (sent|skipped|failed)/;

/**
 * Reminders waiting for the owner: send or skip each one.
 *
 * A section of the inbox page, with its own data and state, so the inbox's
 * requests and the reminders load and fail independently.
 */
@Component({
  selector: 'app-reminder-queue',
  imports: [MatButtonModule, MatProgressSpinnerModule],
  templateUrl: './reminder-queue.html',
  styleUrl: './reminder-queue.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ReminderQueue {
  private readonly api = inject(RemindersApi);
  // The route guard only lets a logged-in owner in, so the owner is set here.
  protected readonly owner = inject(AuthService).owner;
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');

  // Bumped by "Try again"; switchMap drops a request still in flight.
  private readonly reload = signal(0);

  protected readonly state = toSignal(
    toObservable(this.reload).pipe(
      switchMap(() =>
        toViewState(
          this.api.pending(this.owner()!.business_id),
          'Could not load reminders. Try again.',
        ),
      ),
    ),
    { initialValue: { status: 'loading' } as ViewState<Reminder[]> },
  );

  /** Reminders sent or skipped since the list loaded, so they leave it. */
  private readonly handled = signal<ReadonlySet<string>>(new Set());
  /** Reminders with an action in flight, so their buttons are disabled. */
  protected readonly busy = signal<ReadonlySet<string>>(new Set());
  /** An action that failed, shown on its card. */
  protected readonly cardErrors = signal<Readonly<Record<string, string>>>({});
  /** What the last action did, read out by screen readers. */
  protected readonly notice = signal('');

  protected readonly reminders = computed(() => {
    const state = this.state();
    if (state.status !== 'done') return [];
    const zone = this.owner()!.timezone;
    return state.value
      .filter((reminder) => !this.handled().has(reminder.id))
      .map((reminder) => ({ ...reminder, when: formatDateTime(reminder.pickup_at, zone) }));
  });

  protected act(reminder: Reminder, action: Action): void {
    this.setBusy(reminder.id, true);
    this.setCardError(reminder.id, null);
    const businessId = this.owner()!.business_id;
    const request =
      action === 'approve'
        ? this.api.approve(businessId, reminder.id)
        : this.api.skip(businessId, reminder.id);
    request.subscribe({
      next: (outcome) => {
        this.setBusy(reminder.id, false);
        this.remove(reminder.id, describe(outcome));
      },
      error: (error: unknown) => {
        this.setBusy(reminder.id, false);
        const message = explain(error);
        // Sent or skipped already (another tab, or the job): it has nothing left to do here.
        if (ALREADY_HANDLED.test(message)) this.remove(reminder.id, message);
        else this.setCardError(reminder.id, message);
      },
    });
  }

  /** Take a card off the list, say what happened, and move focus to the next card. */
  private remove(id: string, notice: string): void {
    const ids = this.reminders().map((reminder) => reminder.id);
    const at = ids.indexOf(id);
    const next = ids[at + 1] ?? ids[at - 1] ?? null;
    this.handled.update((handled) => new Set([...handled, id]));
    this.notice.set(notice);
    // The focused button is gone with its card; focus the neighbour, or the heading.
    afterNextRender(
      () => {
        const target = next
          ? this.host.nativeElement.querySelector<HTMLElement>(`#reminder-card-${next}`)
          : null;
        (target ?? this.heading().nativeElement).focus();
      },
      { injector: this.injector },
    );
  }

  private setBusy(id: string, busy: boolean): void {
    this.busy.update((ids) => {
      const next = new Set(ids);
      if (busy) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  protected retry(): void {
    this.handled.set(new Set());
    this.busy.set(new Set());
    this.cardErrors.set({});
    this.notice.set('');
    this.reload.update((n) => n + 1);
  }

  private setCardError(id: string, message: string | null): void {
    this.cardErrors.update((errors) => {
      const next = { ...errors };
      if (message) next[id] = message;
      else delete next[id];
      return next;
    });
  }
}

function describe(outcome: ReminderOutcome): string {
  switch (outcome.status) {
    case 'sent':
      return `Reminder sent to ${outcome.recipient}.`;
    case 'skipped':
      return 'Reminder skipped.';
    default:
      return `The reminder to ${outcome.recipient} could not be sent (${outcome.error}). Call the customer instead.`;
  }
}

function explain(error: unknown): string {
  // 409: already handled, the ride was cancelled, or email is turned off. The API says which.
  if (error instanceof HttpErrorResponse && error.status === HttpStatusCode.Conflict) {
    const detail: unknown = error.error?.detail;
    if (typeof detail === 'string') return `${detail}.`;
  }
  return 'That did not go through. Try again.';
}
