import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { PhoneBooking } from '../booking-form/booking-form-api';
import { Booking, BookingCreated, BookingMessage } from './booking';

export type MessageChannel = 'sms' | 'email';

/** What happened to the ride details sent to the driver. */
export interface DriverDetailsResult {
  sent: boolean;
  /** Why they did not go out: no contact, the channel is off, or the provider failed. */
  problem: string | null;
}

export interface BookingRange {
  /** Pickup at or after this instant. */
  start?: Date;
  /** Pickup before this instant. */
  end?: Date;
  /** Only rides with no driver yet. */
  unassigned?: boolean;
}

/**
 * The most bookings one call returns, the API's own maximum. A screen that
 * gets this many says so, rather than silently showing a partial list.
 */
export const BOOKINGS_LIMIT = 500;

/** Typed client for the owner-only booking endpoints. */
@Injectable({ providedIn: 'root' })
export class BookingsApi {
  private readonly http = inject(HttpClient);

  list(businessId: string, range: BookingRange = {}): Observable<Booking[]> {
    let params = new HttpParams().set('limit', BOOKINGS_LIMIT);
    if (range.start) params = params.set('start', range.start.toISOString());
    if (range.end) params = params.set('end', range.end.toISOString());
    if (range.unassigned) params = params.set('unassigned', 'true');
    return this.http.get<Booking[]>(`/v1/businesses/${businessId}/bookings`, { params });
  }

  get(businessId: string, bookingId: string): Observable<Booking> {
    return this.http.get<Booking>(`/v1/businesses/${businessId}/bookings/${bookingId}`);
  }

  /** A booking the owner takes by phone. It is saved as confirmed. */
  createPhoneBooking(businessId: string, booking: PhoneBooking): Observable<BookingCreated> {
    return this.http.post<BookingCreated>(`/v1/businesses/${businessId}/bookings`, {
      source: 'phone',
      ...booking,
    });
  }

  /** Every email and SMS sent about a booking, newest first. */
  messages(businessId: string, bookingId: string): Observable<BookingMessage[]> {
    return this.http.get<BookingMessage[]>(
      `/v1/businesses/${businessId}/bookings/${bookingId}/messages`,
    );
  }

  /** Sends the assigned driver the ride details. Not sending is an answer, not an error. */
  sendDriverDetails(
    businessId: string,
    bookingId: string,
    channel: MessageChannel,
  ): Observable<DriverDetailsResult> {
    return this.http.post<DriverDetailsResult>(
      `/v1/businesses/${businessId}/bookings/${bookingId}/driver/details`,
      { channel },
    );
  }

  /** Puts a driver on the ride, changes him, or takes him off with `null`. */
  assignDriver(
    businessId: string,
    bookingId: string,
    driverId: string | null,
  ): Observable<Booking> {
    return this.http.put<Booking>(`/v1/businesses/${businessId}/bookings/${bookingId}/driver`, {
      driver_id: driverId,
    });
  }
}
