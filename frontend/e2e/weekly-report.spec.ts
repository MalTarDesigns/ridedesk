import { Page, expect, test } from '@playwright/test';

// The seed-demo owner, the same one login-and-list.spec.ts uses.
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
// Set to a folder to save 375px screenshots of each step as proof.
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];
// A week with nothing else booked in the demo data: Mon 1 Feb to Sun 7 Feb 2027.
const WEEK = '2027-W05';

async function snap(page: Page, name: string) {
  if (SCREENSHOTS)
    await page.screenshot({ path: `${SCREENSHOTS}/s15-${name}.png`, fullPage: true });
}

test('the owner reads a week, moves between weeks, and the report survives a failed summary', async ({
  page,
}) => {
  // page.request shares the browser's cookies, so this logs the page in too.
  const login = await page.request.post('/v1/auth/login', {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.status()).toBe(204);
  const { business_id: businessId } = await (await page.request.get('/v1/auth/me')).json();

  // Two airport rides on Tuesday of that week, one paid by Zelle.
  for (const hour of ['09:00', '15:00']) {
    const booked = await page.request.post(`/v1/businesses/${businessId}/bookings`, {
      data: {
        fields: {
          name: `Report ${Date.now().toString(36)}`,
          phone: '+1 555 0142',
          email: 'rider@example.com',
          trip_type: 'airport',
          pickup: '350 5th Ave, New York',
          dropoff: 'JFK Terminal 4',
          airport: 'JFK',
          pickup_at: `2027-02-02T${hour}`,
          passengers: 2,
          vehicle_class: 'sedan',
        },
      },
    });
    expect(booked.status(), await booked.text()).toBe(201);
    if (hour === '09:00') {
      const { id, quote } = await booked.json();
      const paid = await page.request.post(`/v1/businesses/${businessId}/bookings/${id}/payments`, {
        data: { method: 'zelle', amount: quote.total },
      });
      expect(paid.status()).toBe(201);
    }
  }
  // The screen must show what the API computed.
  const report = await (
    await page.request.get(`/v1/businesses/${businessId}/reports/weekly?week=${WEEK}`)
  ).json();
  expect(report.bookings.total).toBeGreaterThanOrEqual(2);

  await page.goto(`/reports?week=${WEEK}`);
  await expect(page.getByRole('heading', { name: 'Weekly report' })).toBeVisible();
  await expect(page.getByText('Feb 1 to Feb 7, 2027')).toBeVisible();
  const bookings = page.getByRole('region', { name: 'Bookings' });
  await expect(bookings.locator('.figure')).toHaveText(String(report.bookings.total));
  const busiest = page.getByRole('region', { name: 'Busiest days' });
  await expect(busiest.getByRole('listitem')).toHaveCount(7);
  await expect(busiest.locator('.busiest')).toContainText('Tue, Feb 2');
  await expect(page.getByRole('region', { name: 'By trip type' })).toContainText(
    'Airport transfer',
  );
  // Payments are counted in the week they were recorded (today), not the ride's week.
  await expect(page.getByRole('region', { name: 'Collected' })).toBeVisible();
  await snap(page, 'report');

  // The mock adapter has no reply queued, so the AI call fails: the report stays.
  await page.getByRole('button', { name: 'Write a summary' }).click();
  const summary = page.getByRole('region', { name: 'Summary' });
  await expect(summary).toContainText('A summary is not available right now.');
  await expect(bookings.locator('.figure')).toHaveText(String(report.bookings.total));
  await snap(page, 'summary-unavailable');

  // Next week, then back.
  await page.getByRole('link', { name: 'Next week' }).click();
  await expect(page).toHaveURL(/week=2027-W06/);
  await expect(page.getByText('Feb 8 to Feb 14, 2027')).toBeVisible();
  await page.getByRole('link', { name: 'Previous week' }).click();
  await expect(page).toHaveURL(/week=2027-W05/);
  await expect(page.getByText('Feb 1 to Feb 7, 2027')).toBeVisible();

  // Every control is a comfortable tap, and nothing is wider than the phone.
  for (const name of ['Previous week', 'Next week']) {
    const box = await page.getByRole('link', { name }).boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(44);
  }
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);
});
