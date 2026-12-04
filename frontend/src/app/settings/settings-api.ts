import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

/** The shapes of `OwnerSettings` and `SettingsUpdate` in backend/ridedesk/owner_settings.py. */
export type Weekday = 'mon' | 'tue' | 'wed' | 'thu' | 'fri' | 'sat' | 'sun';

export interface Pricing {
  currency: string;
  // Decimals arrive and leave as strings, so money is never rounded through a float.
  base_fare: Record<string, string>;
  per_mile: string;
  hourly: { rate: Record<string, string>; minimum_hours: number };
  airport_flat_rates: { airport: string; vehicle_class: string; amount: string }[];
  after_hours: { start: string; end: string; surcharge_percent: string } | null;
  gratuity_percent: string;
}

export interface OpeningHours {
  day: Weekday;
  open: string;
  close: string;
}

export interface MessageTemplate {
  subject: string;
  body: string;
}

export interface OwnerSettings {
  version: number;
  vehicle_classes: { key: string; label: string }[];
  pricing: Pricing;
  hours: OpeningHours[];
  payment_methods: {
    key: string;
    display_name: string;
    kind: 'manual' | 'automatic';
    handle: string | null;
    enabled: boolean;
  }[];
  templates: Record<string, MessageTemplate>;
}

export interface SettingsUpdate {
  /** The version the form loaded; the API refuses a save from an older one. */
  version: number;
  pricing: Pricing;
  hours: OpeningHours[];
  payment_methods: { key: string; handle: string | null; enabled: boolean }[];
  templates: Record<string, MessageTemplate>;
}

/** One rejected value, at its path in the update (for example `['pricing', 'per_mile']`). */
export interface FieldProblem {
  path: (string | number)[];
  message: string;
}

/** Typed client for the owner-only settings endpoints. */
@Injectable({ providedIn: 'root' })
export class SettingsApi {
  private readonly http = inject(HttpClient);

  get(businessId: string): Observable<OwnerSettings> {
    return this.http.get<OwnerSettings>(`/v1/businesses/${businessId}/settings`);
  }

  save(businessId: string, update: SettingsUpdate): Observable<OwnerSettings> {
    return this.http.put<OwnerSettings>(`/v1/businesses/${businessId}/settings`, update);
  }
}

/**
 * The field problems in a 422 from the API. Type errors and config rules
 * arrive in the same FastAPI shape, `{ detail: [{ loc: ['body', ...], msg }] }`.
 */
export function fieldProblems(error: HttpErrorResponse): FieldProblem[] {
  const detail: unknown = error.error?.detail;
  if (!Array.isArray(detail)) return [];
  return detail.map((item: { loc?: (string | number)[]; msg?: string }) => ({
    path: (item.loc ?? []).filter((part, index) => !(index === 0 && part === 'body')),
    message: item.msg ?? 'This value was not accepted.',
  }));
}
