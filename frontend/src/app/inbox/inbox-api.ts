import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Booking, FieldValue } from '../bookings/booking';

/** One field of the business's booking form (`FormField` in backend/ridedesk/config/schema.py). */
export interface FormField {
  key: string;
  label: string;
  type: 'text' | 'textarea' | 'address' | 'datetime' | 'number' | 'select' | 'email' | 'phone';
  required: boolean;
  options: string[];
}

export interface MessagePreview {
  subject: string;
  body: string;
}

/** A draft reply and flags from the AI. Shown to the owner only, never sent or applied. */
export interface AiSuggestion {
  // `unavailable` means the AI call failed; the owner replies from the template.
  status: 'ready' | 'unavailable';
  reply: string | null;
  flags: { key: string; reason: string }[];
}

/** A request waiting for the owner (`InboxItem` in backend/ridedesk/api/v1/inbox.py). */
export interface InboxItem extends Booking {
  confirmation: MessagePreview | null;
  ai_suggestion: AiSuggestion | null;
}

export interface Inbox {
  form_fields: FormField[];
  requests: InboxItem[];
}

/** Typed client for the inbox and the approve and decline actions. Owner only. */
@Injectable({ providedIn: 'root' })
export class InboxApi {
  private readonly http = inject(HttpClient);

  list(businessId: string): Observable<Inbox> {
    return this.http.get<Inbox>(`/v1/businesses/${businessId}/inbox`);
  }

  /** Confirms the request. With `fields`, the owner's edit is checked and repriced first. */
  approve(
    businessId: string,
    bookingId: string,
    fields?: Record<string, FieldValue>,
  ): Observable<Booking> {
    return this.http.post<Booking>(
      `/v1/businesses/${businessId}/bookings/${bookingId}/approve`,
      fields ? { fields } : {},
    );
  }

  decline(businessId: string, bookingId: string): Observable<Booking> {
    return this.http.post<Booking>(
      `/v1/businesses/${businessId}/bookings/${bookingId}/decline`,
      {},
    );
  }
}
