import { Page, expect, test } from '@playwright/test';

// The seed-demo owner, the same one login-and-list.spec.ts uses.
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
// Set to a folder to save 375px screenshots of each step as proof.
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];

async function snap(page: Page, name: string) {
  if (SCREENSHOTS)
    await page.screenshot({ path: `${SCREENSHOTS}/s12-${name}.png`, fullPage: true });
}

test('the owner marks a deposit, the balance and a refund from his phone', async ({ page }) => {
  // page.request shares the browser's cookies, so this logs the page in too.
  const login = await page.request.post('/v1/auth/login', {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.status()).toBe(204);
  const { business_id: businessId } = await (await page.request.get('/v1/auth/me')).json();

  // An airport ride for a week out: a flat rate, so the total is known.
  const day = new Date(Date.now() + 7 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
  const name = `Mark Paid ${Date.now().toString(36)}`;
  const booked = await page.request.post(`/v1/businesses/${businessId}/bookings`, {
    data: {
      fields: {
        name,
        phone: '+1 555 0142',
        email: 'rider@example.com',
        trip_type: 'airport',
        pickup: '350 5th Ave, New York',
        dropoff: 'JFK Terminal 4',
        airport: 'JFK',
        pickup_at: `${day}T10:00`,
        passengers: 2,
        vehicle_class: 'sedan',
      },
    },
  });
  expect(booked.status(), await booked.text()).toBe(201);
  // The customer gets only a receipt, so find the booking the way the owner does.
  const list = await page.request.get(`/v1/businesses/${businessId}/bookings`);
  const booking = (await list.json()).find(
    (b: { fields: Record<string, unknown> }) => b.fields['name'] === name,
  );
  const total = Number(booking.quote.total);

  await page.goto(`/bookings/${booking.id}`);
  const payments = page.getByRole('region', { name: 'Payments' });
  await expect(payments.getByText('Unpaid', { exact: true })).toBeVisible();
  // The form opens with the whole balance and the first enabled method.
  const amount = payments.getByLabel('Amount');
  await expect(amount).toHaveValue(booking.quote.total);
  await expect(payments.getByRole('radio', { name: 'Zelle' })).toBeChecked();
  await snap(page, 'unpaid');

  // A deposit by Zelle, with a note.
  await amount.fill('40');
  await payments.getByLabel('Note (optional)').fill('Deposit');
  await payments.getByRole('button', { name: 'Mark paid' }).click();
  await expect(payments.getByText('Deposit paid', { exact: true })).toBeVisible();
  await expect(payments.getByRole('status')).toContainText('Payment of $40.00 recorded');
  await snap(page, 'deposit-paid');

  // The rest in one tap: cash, with the balance already filled in.
  await expect(amount).toHaveValue((total - 40).toFixed(2));
  await payments.getByRole('radio', { name: 'Cash', exact: true }).click();
  await payments.getByRole('button', { name: 'Mark paid' }).click();
  await expect(payments.getByText('Paid in full', { exact: true })).toBeVisible();
  await expect(amount).toHaveValue('');
  await snap(page, 'paid-in-full');

  // The ride is cancelled and everything goes back.
  await payments.getByRole('radio', { name: 'Refund given' }).click();
  await expect(amount).toHaveValue(total.toFixed(2));
  await payments.getByRole('button', { name: 'Record refund' }).click();
  await expect(payments.getByText('Refunded', { exact: true })).toBeVisible();
  await expect(payments.getByRole('listitem')).toHaveCount(3);

  // Nothing is wider than the phone.
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);
  await snap(page, 'refunded');
});
