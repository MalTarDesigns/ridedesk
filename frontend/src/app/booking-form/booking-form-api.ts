import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { FieldValue, Quote, readableKey } from '../bookings/booking';

/** One configured form field (`FormField` in backend/ridedesk/config/schema.py). */
export interface FormField {
  key: string;
  label: string;
  type: 'text' | 'textarea' | 'address' | 'datetime' | 'number' | 'select' | 'email' | 'phone';
  required: boolean;
  options: string[];
}

/** The business's booking form, from `GET /booking-form`. */
export interface BookingFormConfig {
  currency: string;
  fields: FormField[];
  /** Labels for selects whose options are config keys: field key, then option key. */
  option_labels: Record<string, Record<string, string>>;
}

/** How a select option reads: its configured label, or the key made readable. */
export function optionLabel(form: BookingFormConfig, fieldKey: string, option: string): string {
  return form.option_labels[fieldKey]?.[option] ?? readableKey(option);
}

/** Free text read into form fields (`IntakeParse` in backend/ridedesk/intake.py, S-4). */
export interface IntakeParse {
  fields: Record<string, { value: string | number; confidence: number }>;
  /** Required fields the text does not give. */
  missing: string[];
  /** Fields that need checking: ambiguous, low confidence, or not valid for the field. */
  unclear: string[];
  /** True when the model could not be used; the fields are then empty. */
  fallback: boolean;
}

/**
 * The inputs pricing and the calendar read, under the same keys the form uses
 * (`TripDetails` on the backend, less passengers, which neither reads).
 */
export const TRIP_KEYS = [
  'pickup_at',
  'vehicle_class',
  'pickup',
  'dropoff',
  'hours',
  'airport',
] as const;
export type TripDetails = Partial<Record<(typeof TRIP_KEYS)[number], FieldValue>>;

/** What saving a booking with these details would get, from `POST /bookings/preview`. */
export interface BookingPreview {
  quote: Quote | null;
  missing: string[];
  problem: string | null;
  available: boolean;
}

export interface PhoneBooking {
  fields: Record<string, FieldValue>;
  /** The owner's own price, as a decimal string. It wins over the quote. */
  price: string | null;
  send_confirmation: boolean;
}

/** Typed client for the owner's booking form: its config, the AI parse and the live preview. */
@Injectable({ providedIn: 'root' })
export class BookingFormApi {
  private readonly http = inject(HttpClient);

  form(businessId: string): Observable<BookingFormConfig> {
    return this.http.get<BookingFormConfig>(`/v1/businesses/${businessId}/booking-form`);
  }

  parse(businessId: string, text: string): Observable<IntakeParse> {
    return this.http.post<IntakeParse>(`/v1/businesses/${businessId}/intake/parse`, { text });
  }

  preview(businessId: string, details: TripDetails): Observable<BookingPreview> {
    return this.http.post<BookingPreview>(`/v1/businesses/${businessId}/bookings/preview`, details);
  }
}
