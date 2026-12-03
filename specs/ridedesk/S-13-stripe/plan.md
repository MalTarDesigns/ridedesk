# S-13 plan: Stripe payments

## Status

**State:** done, in review
**Updated:** 2026-12-03
**Now:** Rebased onto the final S-12 (`feat/s-12-manual-payments` 7b8a2b3, PR #12). PR #13 is open against that branch.
**Done:** Tasks 1 to 5 and the rebases. Verify green: ruff, ruff format, mypy strict, pytest 848 passed and 14 skipped (the skips are live provider runs that need keys, four of them Stripe). Frontend lint, format, unit tests and build green, and Playwright 15 passed against a seeded backend (`tmp/s13-e2e.txt`; S-13 changes no screen). With signature verification switched off, the four bad-signature webhook tests fail (`tmp/s13-webhook-mutation.txt`). The webhook is outside S-10's public rate limits and 32 KiB body cap, proven by `test_the_webhook_is_outside_the_public_rate_limits_and_body_cap`.
**Next:** Review and merge after PR #12.
**Blockers:** None.
**Notes:** A live Stripe key (`sk_live_`, `rk_live_`) stops the app unless `RIDEDESK_ENV=production`. S-13 adds no migration: it uses S-12's `payments.idempotency_key` (unique per business) with `stripe:<event id>`, and S-12's `currency` column, filled on write. `record_payment` takes `online=True` only from `record_provider_payment`, so mark paid still refuses an online method. Link amounts follow `booking_total()`, so the owner's price (S-6) wins over the quote, with a test. Tests build settings with `tests.factories.suite_settings`.

Decided now, built later:
- Production still accepts `RIDEDESK_PAYMENTS_PROVIDER=mock`, because a business with no online method enabled never shows a link. S-18 sets `stripe` and both Stripe keys before turning a card method on for a real business.
- Amounts go to Stripe in minor units at two decimals (cents). A zero-decimal currency (JPY, say) would need its own conversion; no business uses one.
- A payment the webhook ignores (wrong amount, wrong currency, unknown booking) is logged, not shown to the owner. An owner-facing alert belongs with the inbox (S-8) if it is ever needed.

## Approach

**1. Payment Links, one per confirmation.** The two Stripe options for "a link the customer pays through" are a Checkout Session and a Payment Link. A Checkout Session's URL expires "anywhere from 30 minutes to 24 hours after Checkout Session creation" ([Create a Checkout Session, `expires_at`](https://docs.stripe.com/api/checkout/sessions/create)), and a confirmation is often read days before the ride. A Payment Link does not expire, takes an inline price (`line_items.price_data` with `unit_amount` and `product_data`, so nothing is set up in the Stripe dashboard first), and can be limited to one completed payment with `restrictions.completed_sessions.limit` ([Create a payment link](https://docs.stripe.com/api/payment-link/create)). So each confirmation creates one Payment Link for one booking and one amount, with `limit: 1` so it cannot be paid twice, and `payment_method_types: ["card"]` so the payment is settled when the checkout completes. Its `metadata` is "automatically copied to checkout sessions created by this payment link" (same page), which is how the webhook finds the booking.

**2. The Stripe adapter (AC-1, AC-3).** `StripePayments` in `ridedesk/adapters/payments.py` implements the existing `PaymentProvider.create_link` with the `stripe` Python SDK's `StripeClient` (v17, which pins API version `2026-11-18.endive`; Stripe's [versioning docs](https://docs.stripe.com/api/versioning) say to match the webhook endpoint's API version to the one the library pins). `create_link` gains a `metadata` keyword so the caller can attach the booking. The registry adds `stripe`, built from `RIDEDESK_STRIPE_SECRET_KEY` (a test-mode `sk_test_...` key), and raises `ProviderNotConfiguredError` without it, so the shared payment contract suite runs against it only when a key is set. A unit test drives the adapter with a fake `StripeClient` to check the request it sends (amount in cents, currency, metadata, the one-payment limit), so it is covered without calling Stripe.

**3. The link in the confirmation (AC-1).** A payment method of kind `automatic` that is enabled in the business config means "take card payments online". `payment_instructions` gets the payments provider from `send_booking_confirmation` and, for each such method, creates a link for the method's deposit (when `deposit_percent` is set) or the full total, and adds a line with the amount and the URL. The link's metadata carries the business id, booking id, method key, amount and currency. No total yet means no link. If Stripe fails, the line is left out and logged, and the confirmation still goes out with the manual methods. Rendering without a provider (a preview) creates no link. Core code never names a method or a vertical.

**4. The webhook (AC-2).** `POST /v1/webhooks/stripe`, in its own router with no owner session, cookie or Origin check (those guard the owner's browser; Stripe is a server, and the signature is its credential):

- Reads the raw body and verifies the `Stripe-Signature` header with `stripe.Webhook.construct_event(payload, sig_header, secret)` and the SDK's default 5 minute tolerance ([Webhooks: verify signatures, prevent replay attacks](https://docs.stripe.com/webhooks)). "Stripe requires the raw body of the request to perform signature verification" (same page), so the body is read as bytes, never parsed first. A bad or missing signature is a 400. No `RIDEDESK_STRIPE_WEBHOOK_SECRET` is a 503.
- Acts on `checkout.session.completed` with `payment_status` `paid`, the event Stripe sends "when customers use a payment link to complete a payment" ([After the payment](https://docs.stripe.com/payment-links/post-payment)). Other event types get a 200 and are ignored.
- Takes the business and booking from the metadata RideDesk set, then checks them: the booking must exist and belong to that business, the currency must match both the metadata and the business config, and `amount_total` must equal the amount the link was made for. Anything else is logged and ignored with a 200 (Stripe would only retry the same event).
- Records a `payments` row through S-12's `record_payment`, so the status updates the same way a manual payment does. The note names the Checkout Session.
- Idempotent on the Stripe event id: "Track event IDs to identify duplicate deliveries" ([Webhooks: handle duplicate events](https://docs.stripe.com/webhooks)). The event is stored as `stripe:<event id>` in S-12's `payments.idempotency_key`, unique per business. A replayed event finds its row and records nothing; two deliveries racing both try to insert, and the unique key turns the second into the first row.

**5. Settings and docs.** `RIDEDESK_PAYMENTS_PROVIDER` accepts `stripe`. New settings `RIDEDESK_STRIPE_SECRET_KEY` and `RIDEDESK_STRIPE_WEBHOOK_SECRET`, with placeholders in `.env.example`. The README gets a Stripe test-mode section: the keys, a card method turned on, and `stripe listen --forward-to localhost:8000/v1/webhooks/stripe` for local webhooks.

## Files

| Path | What |
|---|---|
| `backend/ridedesk/adapters/payments.py`, `adapters/registry.py`, `settings.py` | `StripePayments`, the `stripe` provider, the keys |
| `backend/ridedesk/payments.py`, `messages.py` | The link line in the confirmation, provider payments recorded once |
| `backend/ridedesk/api/v1/webhooks.py`, `api/v1/__init__.py` | The webhook endpoint |
| `backend/tests/test_stripe_adapter.py`, `test_stripe_webhook.py`, `test_payments.py`, `contracts/test_payments_contract.py` | Tests |
| `README.md`, `backend/.env.example` | Stripe test-mode setup |

## Tasks

1. `StripePayments` and the registry entry, test first with a fake client; contract suite parametrized over `mock` and `stripe` (skipped without a key). Verify: `pytest tests/test_stripe_adapter.py tests/contracts/test_payments_contract.py tests/test_adapter_registry.py`.
2. The link line in `payment_instructions`: deposit or full amount, metadata, no total means no link, a provider failure leaves the line out, a preview creates no link. Verify: `pytest tests/test_payments.py tests/test_messages.py`.
3. Provider payments recorded once under `stripe:<event id>` in `idempotency_key`, through `record_provider_payment` (the only caller of `record_payment(online=True)`). Verify: replay, uniqueness and race tests in `tests/test_payments.py`.
4. The webhook, test first with payloads signed by a test secret: a paid event marks the booking paid, a replay records once, bad signature, stale timestamp, wrong amount, wrong currency, a booking from another business, an unknown event type, no secret configured, a foreign Origin and a cookie changing nothing. Verify: `pytest tests/test_stripe_webhook.py`.
5. README, `.env.example`, backlog and plan status. Verify: ruff, ruff format, mypy strict and pytest all green.

## Verify

- Backend: ruff, ruff format, mypy strict and pytest all green, with no test calling Stripe.
- One Alembic head, S-12's `s12_payments`.
