import { BookingFormConfig } from '../booking-form/booking-form-api';
import { Booking, Quote } from '../bookings/booking';
import { PaymentSummary } from '../bookings/payment';
import { Owner } from '../core/auth.service';
import { Driver } from '../drivers/driver';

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
