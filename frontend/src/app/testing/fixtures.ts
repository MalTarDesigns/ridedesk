import { AiCallDetail } from '../ai-calls/ai-call';
import { BookingFormConfig } from '../booking-form/booking-form-api';
import { Booking, Quote } from '../bookings/booking';
import { PaymentSummary } from '../bookings/payment';
import { Owner } from '../core/auth.service';
import { Driver } from '../drivers/driver';
import { WeeklyReport } from '../reports/report';

export const OWNER: Owner = {
  email: 'owner@example.com',
  business_id: 'b-1',
  business_name: 'Demo Rides',
  timezone: 'America/New_York',
};

export function aBooking(overrides: Partial<Booking> = {}): Booking {
  return {
    id: 'k-1',
    business_id: OWNER.business_id,
    source: 'online',
    status: 'requested',
    // 10:00 in New York
    pickup_at: '2026-12-05T15:00:00Z',
    fields: { name: 'Ada Lovelace', pickup: '350 5th Ave', passengers: 8, notes: null },
    quote: {
      currency: 'USD',
      lines: [
        { rule: 'airport_flat_rate', label: 'Airport flat rate', amount: '150.00' },
        { rule: 'gratuity', label: 'Gratuity (20%)', amount: '30.00' },
      ],
      total: '180.00',
    },
    currency: 'USD',
    owner_price: null,
    send_confirmation: false,
    flags: [{ key: 'large_group', reason: '8 passengers (flagged at 7 or more)' }],
    driver_id: null,
    needs_driver: false,
    created_at: '2026-12-03T13:00:00Z',
    first_response_at: null,
    approved_at: null,
    ...overrides,
  };
}

/** A booking form like the car service one, trimmed to one field of each kind. */
export const FORM: BookingFormConfig = {
  currency: 'USD',
  fields: [
    { key: 'name', label: 'Name', type: 'text', required: true, options: [] },
    { key: 'phone', label: 'Phone', type: 'phone', required: true, options: [] },
    { key: 'email', label: 'Email', type: 'email', required: false, options: [] },
    { key: 'pickup', label: 'Pickup address', type: 'address', required: true, options: [] },
    { key: 'pickup_at', label: 'Date and time', type: 'datetime', required: true, options: [] },
    { key: 'passengers', label: 'Passengers', type: 'number', required: true, options: [] },
    {
      key: 'vehicle_class',
      label: 'Vehicle',
      type: 'select',
      required: true,
      options: ['sedan', 'suv'],
    },
    { key: 'airport', label: 'Airport', type: 'select', required: false, options: ['JFK'] },
    { key: 'notes', label: 'Notes', type: 'textarea', required: false, options: [] },
  ],
  option_labels: { vehicle_class: { sedan: 'Luxury sedan', suv: 'Luxury SUV' } },
};

export const QUOTE: Quote = {
  currency: 'USD',
  lines: [
    { rule: 'airport_flat_rate', label: 'Airport flat rate (JFK, suv)', amount: '150.00' },
    { rule: 'gratuity', label: 'Gratuity (20%)', amount: '30.00' },
  ],
  total: '180.00',
};

export function aDriver(overrides: Partial<Driver> = {}): Driver {
  return {
    id: 'd-1',
    name: 'Sam Rivera',
    phone: '+1 555 0101',
    email: 'sam@example.com',
    active: true,
    ...overrides,
  };
}

export function aPaymentSummary(overrides: Partial<PaymentSummary> = {}): PaymentSummary {
  return {
    booking_id: 'k-1',
    status: 'unpaid',
    currency: 'USD',
    total: '180.00',
    paid: '0.00',
    balance: '180.00',
    deposit: '45.00',
    refunded: '0.00',
    credit: null,
    payments: [],
    methods: [
      { key: 'zelle', display_name: 'Zelle', kind: 'manual', enabled: true, instant: true },
      { key: 'cash', display_name: 'Cash', kind: 'manual', enabled: true, instant: false },
      { key: 'check', display_name: 'Check', kind: 'manual', enabled: false, instant: false },
    ],
    ...overrides,
  };
}

export function aWeeklyReport(overrides: Partial<WeeklyReport> = {}): WeeklyReport {
  return {
    week: '2026-W49',
    previous_week: '2026-W48',
    next_week: '2026-W50',
    starts_on: '2026-11-30',
    ends_on: '2026-12-06',
    timezone: OWNER.timezone,
    currency: 'USD',
    metrics: [
      'bookings',
      'revenue',
      'by_trip_type',
      'by_payment_method',
      'busiest_days',
      'response_time',
      'rides_per_driver',
    ],
    bookings: {
      total: 5,
      by_source: [
        { source: 'online', bookings: 3 },
        { source: 'phone', bookings: 2 },
      ],
    },
    revenue: { estimated: '595.50', unpriced_bookings: 1 },
    collected: {
      total: '465.50',
      by_method: [
        { method: 'cash', name: 'Cash', amount: '295.50', refunded: '0.00' },
        { method: 'zelle', name: 'Zelle', amount: '220.00', refunded: '0.00' },
        { method: 'venmo', name: 'Venmo', amount: '-50.00', refunded: '50.00' },
      ],
    },
    by_trip_type: [
      { key: 'airport', label: 'Airport transfer', bookings: 2 },
      { key: null, label: 'Not set', bookings: 3 },
    ],
    by_day: [
      { date: '2026-11-30', bookings: 0 },
      { date: '2026-12-01', bookings: 3 },
      { date: '2026-12-02', bookings: 0 },
      { date: '2026-12-03', bookings: 0 },
      { date: '2026-12-04', bookings: 1 },
      { date: '2026-12-05', bookings: 1 },
      { date: '2026-12-06', bookings: 0 },
    ],
    response_time: { average_seconds: 3900, answered: 3, unanswered: 1 },
    rides_per_driver: [
      { driver_id: 'd1a2b3c4-0000-0000-0000-000000000001', name: 'Ali Khan', rides: 2 },
      { driver_id: null, name: null, rides: 3 },
    ],
    ...overrides,
  };
}

export function anAiCall(overrides: Partial<AiCallDetail> = {}): AiCallDetail {
  return {
    id: 'c-1',
    // 10:00 in New York
    created_at: '2026-12-03T15:00:00Z',
    purpose: 'intake_parse',
    status: 'ok',
    model: 'claude-sonnet-5-5',
    input_tokens: 1200,
    output_tokens: 80,
    latency_ms: 1450,
    cost_usd: '0.003200',
    input: { system: 'Read the request.', user: '<request>Ada, JFK Fri 9pm</request>' },
    output: '{"fields": []}',
    error: null,
    ...overrides,
  };
}
