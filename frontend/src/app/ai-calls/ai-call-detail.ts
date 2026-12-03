import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { RouterLink } from '@angular/router';
import { switchMap } from 'rxjs';
import { ViewState, formatDateTime } from '../bookings/booking';
import { toViewState } from '../bookings/load-state';
import { AuthService } from '../core/auth.service';
import {
  AiCallDetail as Call,
  formatCost,
  formatLatency,
  formatTokens,
  purposeLabel,
  statusLabel,
} from './ai-call';
import { AiCallsApi } from './ai-calls-api';

/** One AI call: its cost and timing, the prompts that went in and the reply that came back. */
@Component({
  selector: 'app-ai-call-detail',
  imports: [RouterLink, MatButtonModule, MatProgressSpinnerModule],
  templateUrl: './ai-call-detail.html',
  styleUrl: './ai-call-detail.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AiCallDetail {
  private readonly api = inject(AiCallsApi);
  private readonly owner = inject(AuthService).owner;

  /** The call id, from the route. */
  readonly id = input.required<string>();

  protected readonly state = toSignal(
    toObservable(this.id).pipe(
      switchMap((id) => toViewState(this.api.get(this.owner()!.business_id, id))),
    ),
    { initialValue: { status: 'loading' } as ViewState<Call> },
  );

  protected readonly view = computed(() => {
    const state = this.state();
    if (state.status !== 'done') return null;
    const call = state.value;
    return {
      purpose: purposeLabel(call.purpose),
      status: statusLabel(call.status),
      ok: call.status === 'ok',
      when: formatDateTime(call.created_at, this.owner()!.timezone),
      facts: [
        { label: 'Model', value: call.model || 'none' },
        { label: 'Tokens', value: formatTokens(call) },
        { label: 'Latency', value: formatLatency(call.latency_ms) },
        { label: 'Cost', value: formatCost(call.cost_usd) },
      ],
      error: call.error,
      system: call.input.system ?? '',
      user: call.input.user ?? '',
      output: call.output,
    };
  });
}
