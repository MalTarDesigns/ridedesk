/** The payment shapes the API returns (`PaymentSummary` in backend/ridedesk/api/v1/payments.py). */
export type PaymentStatus = 'unpaid' | 'deposit_paid' | 'paid_in_full' | 'refunded';
export type PaymentKind = 'payment' | 'refund';

export interface Payment {
  id: string;
  kind: PaymentKind;
  method: string;
  method_name: string;
  // Decimals arrive as strings, so money is never rounded through a float.
  amount: string;
  note: string | null;
  created_at: string;
}

export interface PaymentMethodChoice {
  key: string;
  display_name: string;
  kind: 'manual' | 'automatic';
  enabled: boolean;
  instant: boolean;
}

export interface PaymentSummary {
  booking_id: string;
  status: PaymentStatus;
  currency: string;
  /** Null while the booking has no price. */
  total: string | null;
  paid: string;
  balance: string | null;
  /** Newest first. */
  payments: Payment[];
  /** Enabled methods first. */
  methods: PaymentMethodChoice[];
}

export interface PaymentCreate {
  kind: PaymentKind;
  method: string;
  amount: string;
  note: string | null;
}

export const PAYMENT_STATUS_LABELS: Record<PaymentStatus, string> = {
  unpaid: 'Unpaid',
  deposit_paid: 'Deposit paid',
  paid_in_full: 'Paid in full',
  refunded: 'Refunded',
};
