import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { PaymentCreate, PaymentSummary } from './payment';

/** Typed client for a booking's owner-only payment endpoints. */
@Injectable({ providedIn: 'root' })
export class PaymentsApi {
  private readonly http = inject(HttpClient);

  get(businessId: string, bookingId: string): Observable<PaymentSummary> {
    return this.http.get<PaymentSummary>(url(businessId, bookingId));
  }

  /** Records one payment or refund and returns the booking's new summary. */
  record(businessId: string, bookingId: string, body: PaymentCreate): Observable<PaymentSummary> {
    return this.http.post<PaymentSummary>(url(businessId, bookingId), body);
  }
}

function url(businessId: string, bookingId: string): string {
  return `/v1/businesses/${businessId}/bookings/${bookingId}/payments`;
}
