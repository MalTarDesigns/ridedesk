import { Page, expect, test } from '@playwright/test';
import { readFile } from 'node:fs/promises';

// The seed-demo owner, the same one login-and-list.spec.ts uses.
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
// Set to a folder to save 375px screenshots of each step as proof.
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];
const DAY = 24 * 60 * 60 * 1000;
// A week about nine weeks out, clear of the rides the other tests book.
const MONDAY = (() => {
  const day = new Date(Date.now() + 63 * DAY);
  return new Date(
    Date.UTC(
      day.getUTCFullYear(),
      day.getUTCMonth(),
      day.getUTCDate() - ((day.getUTCDay() + 6) % 7),
    ),
  );
})();
const plusDays = (days: number) => new Date(MONDAY.getTime() + days * DAY);
const WEEK = isoWeek(MONDAY);
const NEXT_WEEK = isoWeek(plusDays(7));
const TUESDAY = plusDays(1).toISOString().slice(0, 10);

/** The ISO week (YYYY-Www) of a UTC date: the week that holds its Thursday. */
function isoWeek(date: Date): string {
  const thursday = new Date(date.getTime() + (3 - ((date.getUTCDay() + 6) % 7)) * DAY);
  const year = thursday.getUTCFullYear();
  const week = Math.floor((thursday.getTime() - Date.UTC(year, 0, 1)) / DAY / 7) + 1;
  return `${year}-W${String(week).padStart(2, '0')}`;
}

/** The week's dates as the screen writes them, for example "Feb 1 to Feb 7, 2027". */
function range(monday: Date): string {
  const format = (date: Date, options: Intl.DateTimeFormatOptions) =>
    new Intl.DateTimeFormat('en-US', { ...options, timeZone: 'UTC' }).format(date);
  const sunday = new Date(monday.getTime() + 6 * DAY);
  return `${format(monday, { month: 'short', day: 'numeric' })} to ${format(sunday, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  })}`;
}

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

  // Two airport rides on Tuesday of that week, the first paid by Zelle.
  let hour = 8;
  for (const paidByZelle of [true, false]) {
    const name = `Report ${hour} ${Date.now().toString(36)}`;
    let booked;
    // Other specs book random days too: when one holds this hour, try a later one.
    do {
      booked = await page.request.post(`/v1/businesses/${businessId}/bookings`, {
        data: {
          fields: {
            name,
            phone: '+1 555 0142',
            email: 'rider@example.com',
            trip_type: 'airport',
            pickup: '350 5th Ave, New York',
            dropoff: 'JFK Terminal 4',
            airport: 'JFK',
            pickup_at: `${TUESDAY}T${String(hour).padStart(2, '0')}:00`,
            passengers: 2,
            vehicle_class: 'sedan',
          },
        },
      });
      hour += 2;
    } while (booked.status() === 409 && hour < 21);
    expect(booked.status(), await booked.text()).toBe(201);
    if (paidByZelle) {
      // The customer gets only a receipt, so find the booking the way the owner does.
      const list = await page.request.get(`/v1/businesses/${businessId}/bookings`);
      const booking = (await list.json()).find(
        (b: { fields: Record<string, unknown> }) => b.fields['name'] === name,
      );
      const paid = await page.request.post(
        `/v1/businesses/${businessId}/bookings/${booking.id}/payments`,
        {
          data: {
            method: 'zelle',
            amount: booking.quote.total,
            idempotency_key: crypto.randomUUID(),
          },
        },
      );
      expect(paid.status(), await paid.text()).toBe(201);
    }
  }
  // The screen must show what the API computed.
  const report = await (
    await page.request.get(`/v1/businesses/${businessId}/reports/weekly?week=${WEEK}`)
  ).json();
  expect(report.bookings.total).toBeGreaterThanOrEqual(2);

  await page.goto(`/reports?week=${WEEK}`);
  await expect(page.getByRole('heading', { name: 'Weekly report' })).toBeVisible();
  await expect(page.getByText(range(MONDAY))).toBeVisible();
  const bookings = page.getByRole('region', { name: 'Bookings' });
  await expect(bookings.locator('.figure')).toHaveText(String(report.bookings.total));
  const busiest = page.getByRole('region', { name: 'Busiest days' });
  await expect(busiest.getByRole('listitem')).toHaveCount(7);
  await expect(busiest.locator('.busiest')).toContainText('Tue,');
  await expect(page.getByRole('region', { name: 'By trip type' })).toContainText(
    'Airport transfer',
  );
  // Payments are counted in the week they were recorded (today), not the ride's week.
  await expect(page.getByRole('region', { name: 'Collected' })).toBeVisible();
  await snap(page, 'report');

  // The PDF export is the same week, downloaded with the owner's cookie.
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: 'Download PDF' }).click(),
  ]);
  expect(download.suggestedFilename()).toBe(`weekly-report-${WEEK}.pdf`);
  const pdf = await readFile(await download.path());
  expect(pdf.subarray(0, 4).toString()).toBe('%PDF');

  // The mock adapter has no reply queued, so the AI call fails: the report stays.
  await page.getByRole('button', { name: 'Write a summary' }).click();
  const summary = page.getByRole('region', { name: 'Summary' });
  await expect(summary).toContainText('A summary is not available right now.');
  await expect(bookings.locator('.figure')).toHaveText(String(report.bookings.total));
  await snap(page, 'summary-unavailable');

  // Next week, then back.
  await page.getByRole('link', { name: 'Next week' }).click();
  await expect(page).toHaveURL(new RegExp(`week=${NEXT_WEEK}`));
  await expect(page.getByText(range(plusDays(7)))).toBeVisible();
  await page.getByRole('link', { name: 'Previous week' }).click();
  await expect(page).toHaveURL(new RegExp(`week=${WEEK}`));
  await expect(page.getByText(range(MONDAY))).toBeVisible();

  // This week holds the payment recorded above.
  await page.getByRole('link', { name: 'Back to this week' }).click();
  await expect(page).toHaveURL(/\/reports$/);
  await expect(page.getByRole('region', { name: 'Collected' })).toContainText('Zelle');
  await snap(page, 'this-week');

  // Every control is a comfortable tap, and nothing is wider than the phone.
  for (const name of ['Previous week', 'Next week', 'Download PDF']) {
    const box = await page.getByRole('link', { name }).boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(44);
  }
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);
});
