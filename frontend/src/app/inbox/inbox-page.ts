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
import { switchMap } from 'rxjs';
import { ViewState, customerName } from '../bookings/booking';
import { toViewState } from '../bookings/load-state';
import { AuthService } from '../core/auth.service';
import { Inbox, InboxApi } from './inbox-api';
import { Outcome, RequestCard } from './request-card';

/** Online requests waiting for the owner, soonest pickup first. */
@Component({
  selector: 'app-inbox-page',
  imports: [RequestCard, MatButtonModule, MatProgressSpinnerModule],
  templateUrl: './inbox-page.html',
  styleUrl: './inbox-page.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class InboxPage {
  private readonly api = inject(InboxApi);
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
      switchMap(() => toViewState(this.api.list(this.owner()!.business_id))),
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

  protected onHandled({ action, booking }: Outcome): void {
    this.handled.update((ids) => new Set([...ids, booking.id]));
    this.announcement.set(`${customerName(booking)}: request ${action}.`);
    // The card that had focus is gone, so focus moves to the top of the list.
    this.heading().nativeElement.focus();
  }
}
