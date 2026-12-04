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

/**
 * A failed call. `problems` maps a form key to what is wrong with it (422s);
 * `detail` is the API's own sentence, when it sent one (a 429's, for example).
 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly problems: Record<string, string> = {},
    readonly detail?: string,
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

  /** `website` is the form's honeypot: people never see it, so only a bot fills it in. */
  book(apiUrl: string, businessId: string, fields: FieldValues, website = '') {
    const body = website ? { fields, website } : { fields };
    return this.call<BookingReceipt>(apiUrl, businessId, 'bookings', { body });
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
      throw await errorFrom(response);
    }
    return (await response.json()) as T;
  }
}

/** The error for a failed response: 422 problems keyed by the last part of
 * each problem's location, or the API's own `detail` sentence. */
async function errorFrom(response: Response): Promise<ApiError> {
  const body = (await response.json().catch(() => null)) as {
    detail?: string | { loc?: unknown[]; msg?: string }[];
  } | null;
  const detail = body?.detail;
  const problems: Record<string, string> = {};
  if (response.status === 422 && Array.isArray(detail)) {
    for (const { loc, msg } of detail) {
      const key = loc?.at(-1);
      if (typeof key === 'string' && msg && !(key in problems)) problems[key] = msg;
    }
  }
  return new ApiError(response.status, problems, typeof detail === 'string' ? detail : undefined);
}
