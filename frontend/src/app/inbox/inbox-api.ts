import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Booking, FieldValue } from '../bookings/booking';

export interface MessagePreview {
  subject: string;
  body: string;
}

/** A draft reply and flags from the AI. Shown to the owner only, never sent or applied. */
export interface AiSuggestion {
  // `unavailable` means the AI call failed; the owner replies from the template.
  status: 'ready' | 'unavailable';
  reply: string | null;
  /** Why a reply the model wrote is not shown: it named a price. */
  reply_withheld: 'price' | null;
  flags: { key: string; reason: string }[];
}

/** A request waiting for the owner (`InboxItem` in backend/ridedesk/api/v1/inbox.py). */
export interface InboxItem extends Booking {
  /** The confirmation exactly as approval sends it, or null without a template. */
  confirmation: MessagePreview | null;
  ai_suggestion: AiSuggestion | null;
}

/** The approve response: the booking, and whether the customer's confirmation went out. */
export interface ApprovedBooking extends Booking {
  confirmation: { sent: boolean; problem: string | null };
}

/** Typed client for the inbox and the approve and decline actions. Owner only. */
@Injectable({ providedIn: 'root' })
export class InboxApi {
  private readonly http = inject(HttpClient);

  list(businessId: string): Observable<InboxItem[]> {
    return this.http.get<InboxItem[]>(`/v1/businesses/${businessId}/inbox`);
  }

  /** Confirms the request. With `fields`, the owner's edit is checked and repriced first. */
  approve(
    businessId: string,
    bookingId: string,
    fields?: Record<string, FieldValue>,
  ): Observable<ApprovedBooking> {
    return this.http.post<ApprovedBooking>(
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
