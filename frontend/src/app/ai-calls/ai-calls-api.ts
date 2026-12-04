import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { AI_CALLS_PAGE_SIZE, AiCallDetail, AiCallFilters, AiCallPage } from './ai-call';

/** Typed client for the owner-only AI call log endpoints. */
@Injectable({ providedIn: 'root' })
export class AiCallsApi {
  private readonly http = inject(HttpClient);

  /** A page of calls, newest first. */
  list(businessId: string, filters: AiCallFilters = {}): Observable<AiCallPage> {
    let params = new HttpParams()
      .set('limit', AI_CALLS_PAGE_SIZE)
      .set('offset', filters.offset ?? 0);
    if (filters.purpose) params = params.set('purpose', filters.purpose);
    if (filters.status) params = params.set('status', filters.status);
    return this.http.get<AiCallPage>(url(businessId), { params });
  }

  get(businessId: string, callId: string): Observable<AiCallDetail> {
    return this.http.get<AiCallDetail>(`${url(businessId)}/${callId}`);
  }
}

function url(businessId: string): string {
  return `/v1/businesses/${businessId}/ai-calls`;
}
