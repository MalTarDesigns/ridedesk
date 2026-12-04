import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { Router, RouterLink } from '@angular/router';
import { switchMap } from 'rxjs';
import { ViewState, formatDateTime } from '../bookings/booking';
import { toViewState } from '../bookings/load-state';
import { AuthService } from '../core/auth.service';
import {
  AI_CALLS_PAGE_SIZE,
  AiCallFilters,
  AiCallPage,
  PURPOSE_LABELS,
  STATUS_LABELS,
  formatCost,
  formatLatency,
  formatTokens,
  purposeLabel,
  statusLabel,
} from './ai-call';
import { AiCallsApi } from './ai-calls-api';

/** The API's largest offset. */
const MAX_OFFSET = 1_000_000;

/** The `offset` query parameter as a whole number from 0 to MAX_OFFSET; 0 when unreadable. */
function readOffset(value: string | undefined): number {
  const offset = Number.parseInt(value ?? '', 10);
  return Number.isNaN(offset) ? 0 : Math.min(Math.max(offset, 0), MAX_OFFSET);
}

const options = (labels: Record<string, string>) =>
  Object.entries(labels).map(([key, label]) => ({ key, label }));

/**
 * Every AI call the business made, newest first: what it was for, whether it
 * worked, and its tokens, latency and cost. Filters and the page live in the
 * query string, so the back button returns to the same page.
 */
@Component({
  selector: 'app-ai-calls-list',
  imports: [
    RouterLink,
    MatButtonModule,
    MatFormFieldModule,
    MatProgressSpinnerModule,
    MatSelectModule,
  ],
  templateUrl: './ai-calls-list.html',
  styleUrl: './ai-calls-list.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AiCallsList {
  private readonly api = inject(AiCallsApi);
  private readonly router = inject(Router);
  private readonly owner = inject(AuthService).owner;

  /** Query parameters. */
  readonly purpose = input<string | undefined>();
  readonly status = input<string | undefined>();
  readonly offset = input<string | undefined>();

  protected readonly purposes = options(PURPOSE_LABELS);
  protected readonly statuses = options(STATUS_LABELS);

  private readonly filters = computed<AiCallFilters>(() => {
    const status = this.status();
    return {
      purpose: this.purpose(),
      // A hand-edited URL may hold anything; the API would answer 422.
      status: status && Object.hasOwn(STATUS_LABELS, status) ? status : undefined,
      offset: readOffset(this.offset()),
    };
  });

  // Bumped by "Try again"; switchMap drops a request still in flight.
  private readonly reload = signal(0);

  protected readonly state = toSignal(
    toObservable(computed(() => ({ filters: this.filters(), reload: this.reload() }))).pipe(
      switchMap(({ filters }) => toViewState(this.api.list(this.owner()!.business_id, filters))),
    ),
    { initialValue: { status: 'loading' } as ViewState<AiCallPage> },
  );

  protected readonly view = computed(() => {
    const state = this.state();
    if (state.status !== 'done') return null;
    const page = state.value;
    const zone = this.owner()!.timezone;
    return {
      total: page.total,
      from: page.offset + 1,
      to: page.offset + page.items.length,
      newer: page.offset > 0 ? Math.max(0, page.offset - AI_CALLS_PAGE_SIZE) : null,
      older: page.offset + page.items.length < page.total ? page.offset + page.items.length : null,
      calls: page.items.map((call) => ({
        id: call.id,
        when: formatDateTime(call.created_at, zone),
        purpose: purposeLabel(call.purpose),
        status: statusLabel(call.status),
        ok: call.status === 'ok',
        model: call.model || 'none',
        tokens: formatTokens(call),
        latency: formatLatency(call.latency_ms),
        cost: formatCost(call.cost_usd),
      })),
    };
  });

  /** Changes one filter and goes back to the first page. */
  protected filter(name: 'purpose' | 'status', value: string): void {
    void this.router.navigate([], {
      queryParams: { [name]: value || null, offset: null },
      queryParamsHandling: 'merge',
    });
  }

  protected goTo(offset: number): void {
    void this.router.navigate([], {
      queryParams: { offset: offset || null },
      queryParamsHandling: 'merge',
    });
  }

  protected retry(): void {
    this.reload.update((n) => n + 1);
  }
}
