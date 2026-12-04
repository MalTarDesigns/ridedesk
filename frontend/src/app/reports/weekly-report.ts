import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  signal,
} from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { RouterLink } from '@angular/router';
import { switchMap, tap } from 'rxjs';
import { SOURCE_LABELS, ViewState, formatMoney } from '../bookings/booking';
import { toViewState } from '../bookings/load-state';
import { AuthService } from '../core/auth.service';
import { WeeklyReport, formatDay, formatDuration } from './report';
import { ReportsApi } from './reports-api';

type SummaryState =
  | { status: 'idle' }
  | { status: 'writing' }
  | { status: 'done'; text: string }
  | { status: 'unavailable' };

/**
 * The owner's week at a glance: bookings, revenue, payments, busiest days,
 * response time and rides per driver, with an optional AI summary on request.
 */
@Component({
  selector: 'app-weekly-report',
  imports: [RouterLink, MatButtonModule, MatProgressSpinnerModule],
  templateUrl: './weekly-report.html',
  styleUrl: './weekly-report.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class WeeklyReportPage {
  private readonly api = inject(ReportsApi);
  private readonly owner = inject(AuthService).owner;

  /** The ISO week from the `week` query parameter; this week when absent. */
  readonly week = input<string | undefined>();

  protected readonly summary = signal<SummaryState>({ status: 'idle' });
  protected readonly state = toSignal(
    toObservable(this.week).pipe(
      tap(() => this.summary.set({ status: 'idle' })),
      switchMap((week) => toViewState(this.api.weekly(this.owner()!.business_id, week ?? null))),
    ),
    { initialValue: { status: 'loading' } as ViewState<WeeklyReport> },
  );

  /** The last report loaded, kept while the next week loads so the week links stay put. */
  private readonly shown = linkedSignal<ViewState<WeeklyReport>, WeeklyReport | null>({
    source: this.state,
    computation: (state, previous) =>
      state.status === 'done' ? state.value : (previous?.value ?? null),
  });

  protected readonly nav = computed(() => {
    const report = this.shown();
    if (!report) return null;
    return {
      // The shown week, like the range beside it, even while the next one loads.
      pdfUrl: this.api.pdfUrl(this.owner()!.business_id, report.week),
      previousWeek: report.previous_week,
      nextWeek: report.next_week,
      range: `${formatDay(report.starts_on, { month: 'short', day: 'numeric' })} to ${formatDay(
        report.ends_on,
        { month: 'short', day: 'numeric', year: 'numeric' },
      )}`,
    };
  });

  protected readonly view = computed(() => {
    const state = this.state();
    if (state.status !== 'done') return null;
    const report = state.value;
    const money = (amount: string) => formatMoney(amount, report.currency);
    const busiest = Math.max(...report.by_day.map((day) => day.bookings));
    const response = report.response_time;
    return {
      week: report.week,
      shows: (metric: string) => report.metrics.includes(metric),
      bookings: report.bookings.total,
      bySource: report.bookings.by_source.map((row) => ({
        label: SOURCE_LABELS[row.source],
        bookings: row.bookings,
      })),
      estimated: money(report.revenue.estimated),
      unpriced: report.revenue.unpriced_bookings,
      collected: money(report.collected.total),
      byMethod: report.collected.by_method.map((row) => ({
        key: row.method,
        name: row.name,
        amount: money(row.amount),
      })),
      byTripType: report.by_trip_type,
      days: report.by_day.map((day) => ({
        date: day.date,
        label: formatDay(day.date, { weekday: 'short', month: 'short', day: 'numeric' }),
        bookings: day.bookings,
        busiest: busiest > 0 && day.bookings === busiest,
        // Bar length relative to the busiest day.
        share: busiest ? (day.bookings / busiest) * 100 : 0,
      })),
      response: response.average_seconds === null ? null : formatDuration(response.average_seconds),
      answered: response.answered,
      unanswered: response.unanswered,
      drivers: report.rides_per_driver.map((row) => ({
        key: row.driver_id ?? 'unassigned',
        name: row.name ?? 'Unassigned',
        rides: row.rides,
      })),
    };
  });

  protected writeSummary(): void {
    const view = this.view();
    if (!view || this.summary().status === 'writing') return;
    const week = view.week;
    this.summary.set({ status: 'writing' });
    this.api.summary(this.owner()!.business_id, week).subscribe({
      next: (result) => {
        if (this.view()?.week !== week) return; // the owner moved on to another week
        this.summary.set(
          result.summary ? { status: 'done', text: result.summary } : { status: 'unavailable' },
        );
      },
      error: () => {
        if (this.view()?.week === week) this.summary.set({ status: 'unavailable' });
      },
    });
  }
}
