import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

/** A reminder written by the job, waiting for the owner. */
export interface Reminder {
  /** The reminder message's id, used to send or skip it. */
  id: string;
  booking_id: string;
  pickup_at: string;
  recipient: string;
  subject: string | null;
  body: string;
  created_at: string;
}

/** The stored message after an action: sent or failed when approved, skipped when skipped. */
export interface ReminderOutcome {
  id: string;
  status: 'pending' | 'sent' | 'failed' | 'skipped';
  recipient: string;
  error: string | null;
}

/** Typed client for the owner-only reminder endpoints. */
@Injectable({ providedIn: 'root' })
export class RemindersApi {
  private readonly http = inject(HttpClient);

  pending(businessId: string): Observable<Reminder[]> {
    return this.http.get<Reminder[]>(`/v1/businesses/${businessId}/reminders`);
  }

  approve(businessId: string, reminderId: string): Observable<ReminderOutcome> {
    return this.act(businessId, reminderId, 'approve');
  }

  skip(businessId: string, reminderId: string): Observable<ReminderOutcome> {
    return this.act(businessId, reminderId, 'skip');
  }

  private act(businessId: string, reminderId: string, action: string): Observable<ReminderOutcome> {
    return this.http.post<ReminderOutcome>(
      `/v1/businesses/${businessId}/reminders/${reminderId}/${action}`,
      {},
    );
  }
}
