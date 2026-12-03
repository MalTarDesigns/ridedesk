import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Booking } from './booking';

export interface BookingRange {
  /** Pickup at or after this instant. */
  start?: Date;
  /** Pickup before this instant. */
  end?: Date;
}

/** Typed client for the owner-only booking endpoints. */
@Injectable({ providedIn: 'root' })
export class BookingsApi {
  private readonly http = inject(HttpClient);

  list(businessId: string, range: BookingRange = {}): Observable<Booking[]> {
    let params = new HttpParams();
    if (range.start) params = params.set('start', range.start.toISOString());
    if (range.end) params = params.set('end', range.end.toISOString());
    return this.http.get<Booking[]>(`/v1/businesses/${businessId}/bookings`, { params });
  }

  get(businessId: string, bookingId: string): Observable<Booking> {
    return this.http.get<Booking>(`/v1/businesses/${businessId}/bookings/${bookingId}`);
  }
}
