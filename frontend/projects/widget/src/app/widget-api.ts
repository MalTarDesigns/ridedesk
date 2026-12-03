import { Injectable } from '@angular/core';

/** The business's public config: `GET /v1/businesses/{id}/public-config`. */
export interface PublicConfig {
  name: string;
  branding: Branding;
  form_fields: PublicFormField[];
  /** The form keys the quote endpoint reads. */
  quote_fields: string[];
}

export interface Branding {
  logo_url: string | null;
  primary_color: string;
  accent_color: string;
  font_family: string;
}

export type FieldType =
  'text' | 'textarea' | 'address' | 'datetime' | 'number' | 'select' | 'email' | 'phone';

export interface PublicFormField {
  key: string;
  label: string;
  type: FieldType;
  required: boolean;
  options: { value: string; label: string }[];
}

export interface Quote {
  currency: string;
  lines: { rule: string; label: string; amount: string }[];
  total: string;
}

/** What a customer gets back for a request: no internal details. */
export interface BookingReceipt {
  booking_number: string;
  status: string;
  estimate: { currency: string; total: string } | null;
}

/** Form values as the API takes them. */
export type FieldValues = Record<string, string | number>;

/** A failed call. `problems` maps a form key to what is wrong with it (422s). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly problems: Record<string, string> = {},
  ) {
    super(`RideDesk API answered ${status}`);
  }
}

/**
 * The three public routes the widget calls. Plain `fetch`: no cookies are sent
 * (the API never allows credentials cross-origin), and it keeps the bundle small.
 */
@Injectable({ providedIn: 'root' })
export class WidgetApi {
  config(apiUrl: string, businessId: string, signal?: AbortSignal): Promise<PublicConfig> {
    return this.call(apiUrl, businessId, 'public-config', { signal });
  }

  quote(apiUrl: string, businessId: string, details: FieldValues, signal?: AbortSignal) {
    return this.call<Quote>(apiUrl, businessId, 'quotes', { body: details, signal });
  }

  book(apiUrl: string, businessId: string, fields: FieldValues) {
    return this.call<BookingReceipt>(apiUrl, businessId, 'bookings', { body: { fields } });
  }

  private async call<T>(
    apiUrl: string,
    businessId: string,
    route: string,
    { body, signal }: { body?: object; signal?: AbortSignal },
  ): Promise<T> {
    const url = `${apiUrl}/v1/businesses/${encodeURIComponent(businessId)}/${route}`;
    const response = await fetch(url, {
      method: body ? 'POST' : 'GET',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      credentials: 'omit',
      signal,
    });
    if (!response.ok) {
      throw new ApiError(response.status, await problemsFrom(response));
    }
    return (await response.json()) as T;
  }
}

/** FastAPI 422 details, keyed by the last part of each problem's location. */
async function problemsFrom(response: Response): Promise<Record<string, string>> {
  if (response.status !== 422) return {};
  const body = (await response.json().catch(() => null)) as {
    detail?: { loc?: unknown[]; msg?: string }[];
  } | null;
  const problems: Record<string, string> = {};
  for (const { loc, msg } of Array.isArray(body?.detail) ? body.detail : []) {
    const key = loc?.at(-1);
    if (typeof key === 'string' && msg && !(key in problems)) problems[key] = msg;
  }
  return problems;
}
