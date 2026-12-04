import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { ReportSummary, WeeklyReport } from './report';

/** Typed client for the owner-only weekly report endpoints. */
@Injectable({ providedIn: 'root' })
export class ReportsApi {
  private readonly http = inject(HttpClient);

  /** The report for an ISO week, or for this week when `week` is null. */
  weekly(businessId: string, week: string | null): Observable<WeeklyReport> {
    const params = week ? { week } : undefined;
    return this.http.get<WeeklyReport>(url(businessId), { params });
  }

  /** Asks the AI for a plain-English summary of the week. Never fails the report. */
  summary(businessId: string, week: string): Observable<ReportSummary> {
    return this.http.post<ReportSummary>(`${url(businessId)}/summary`, null, { params: { week } });
  }
}

function url(businessId: string): string {
  return `/v1/businesses/${businessId}/reports/weekly`;
}
