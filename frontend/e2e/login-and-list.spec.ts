import { APIRequestContext, Page, expect, test } from '@playwright/test';

// The seed-demo owner. CI and local runs pass the same password to seed-demo.
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
// Set to a folder to save 375px screenshots of each screen as proof.
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];

/** A pickup time `days` ahead at 10:00, as the booking form takes it (local, no zone). */
function pickupAt(days: number, hour = 10): string {
  const date = new Date(Date.now() + days * 24 * 60 * 60 * 1000);
  const day = date.toISOString().slice(0, 10);
  return `${day}T${String(hour).padStart(2, '0')}:00`;
}

/** Customers book through the public API, the way the website widget will. */
async function book(request: APIRequestContext, businessId: string, name: string, days: number) {
  const response = await request.post(`/v1/businesses/${businessId}/bookings`, {
    data: {
      fields: {
        name,
        phone: '+1 555 0142',
        email: 'rider@example.com',
        trip_type: 'airport',
        pickup: '350 5th Ave, New York',
        dropoff: 'JFK Terminal 4',
        airport: 'JFK',
        pickup_at: pickupAt(days),
        passengers: days === 2 ? 8 : 2,
        vehicle_class: 'suv',
      },
    },
  });
  expect(response.status(), await response.text()).toBe(201);
}

async function snap(page: Page, name: string) {
  if (SCREENSHOTS) await page.screenshot({ path: `${SCREENSHOTS}/s5-${name}.png`, fullPage: true });
}

test('the owner logs in and sees his bookings in the list, the calendar and the detail', async ({
  page,
  request,
}) => {
  // Find the demo business through the API, then add two bookings to show.
  const login = await request.post('/v1/auth/login', {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.status()).toBe(204);
  const { business_id: businessId } = await (await request.get('/v1/auth/me')).json();
  const tag = Date.now().toString(36);
  await book(request, businessId, `Ada Lovelace ${tag}`, 2);
  await book(request, businessId, `Grace Hopper ${tag}`, 3);

  // A visitor without a session is sent to login.
  await page.goto('/bookings');
  await expect(page).toHaveURL(/\/login/);
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
  await snap(page, 'login');

  // A wrong password says so, without saying which part was wrong.
  await page.getByLabel('Email').fill(EMAIL);
  await page.getByLabel('Password').fill('not-the-password');
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page.getByRole('alert')).toContainText('do not match');

  await page.getByLabel('Password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Log in' }).click();

  // The list loads from the API, soonest first.
  await expect(page).toHaveURL(/\/bookings$/);
  const list = page.getByRole('list', { name: 'Upcoming bookings' });
  const ada = list.getByRole('link', { name: new RegExp(`Ada Lovelace ${tag}`) });
  const grace = list.getByRole('link', { name: new RegExp(`Grace Hopper ${tag}`) });
  await expect(ada).toBeVisible();
  await expect(grace).toBeVisible();
  await expect(ada).toContainText('Large group');
  await snap(page, 'list');

  // Nothing is wider than the phone.
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);

  // The calendar marks the day and lists its bookings.
  await page.getByRole('tab', { name: 'Calendar' }).click();
  const day = pickupAt(2).slice(0, 10);
  const [year, month, date] = day.split('-').map(Number);
  const monthName = new Date(Date.UTC(year, month - 1, date)).toLocaleString('en-US', {
    month: 'long',
    timeZone: 'UTC',
  });
  // Wait for the calendar itself: right after the tab click the list's own
  // heading can still be on screen, and reading it would wrongly page ahead.
  await expect(page).toHaveURL(/\/calendar$/);
  await expect(page.getByRole('button', { name: 'Next month' })).toBeVisible();
  // Bookings near the end of the month can fall in the next one.
  const title = page.getByRole('heading', { level: 1 });
  if (!(await title.textContent())?.includes(monthName)) {
    await page.getByRole('button', { name: 'Next month' }).click();
  }
  await page.getByRole('button', { name: new RegExp(`${monthName} ${date},.*booking`) }).click();
  await expect(page.getByRole('link', { name: new RegExp(`Ada Lovelace ${tag}`) })).toBeVisible();
  await snap(page, 'calendar');

  // The detail screen shows the quote and the flag's reason.
  await page.getByRole('link', { name: new RegExp(`Ada Lovelace ${tag}`) }).click();
  await expect(page.getByRole('heading', { name: `Ada Lovelace ${tag}` })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Quote' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Quote' }).getByText('Total')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Needs a look' })).toBeVisible();
  await snap(page, 'detail');

  // Logging out ends the session.
  await page.getByRole('button', { name: 'Log out' }).click();
  await expect(page).toHaveURL(/\/login/);
  await page.goto('/bookings');
  await expect(page).toHaveURL(/\/login/);
});
