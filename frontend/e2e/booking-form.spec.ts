import { Page, expect, test } from '@playwright/test';

// The seed-demo owner, as in login-and-list.spec.ts.
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];

/**
 * A day far enough ahead, and different each run, for a confirmed booking:
 * confirmed bookings hold the calendar, so reruns on one database must not clash.
 */
function freeDay(): number {
  return 30 + Math.floor(Math.random() * 600);
}

/** A local pickup time `days` ahead, as a datetime-local input takes it. */
function pickupAt(days: number, hour = 10): string {
  const date = new Date(Date.now() + days * 24 * 60 * 60 * 1000);
  return `${date.toISOString().slice(0, 10)}T${String(hour).padStart(2, '0')}:00`;
}

async function snap(page: Page, name: string) {
  if (SCREENSHOTS) await page.screenshot({ path: `${SCREENSHOTS}/s6-${name}.png`, fullPage: true });
}

async function logIn(page: Page) {
  await page.goto('/login');
  await page.getByLabel('Email').fill(EMAIL);
  await page.getByLabel('Password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(/\/bookings$/);
}

async function choose(page: Page, label: string, option: string) {
  await page.getByRole('combobox', { name: label }).click();
  await page.getByRole('option', { name: option, exact: true }).click();
}

/** The rest of a car service booking, by hand. */
async function fillTrip(page: Page, name: string, days = freeDay()) {
  await page.getByLabel('Your name').fill(name);
  await page.getByLabel('Phone').fill('+1 555 0142');
  await page.getByLabel('Email').fill('rider@example.com');
  await choose(page, 'Trip type', 'Airport transfer');
  await page.getByLabel('Pickup address').fill('350 5th Ave, New York');
  await page.getByLabel('Date and time').fill(pickupAt(days));
  await page.getByLabel('Passengers').fill('3');
  await choose(page, 'Vehicle', 'Luxury SUV');
  await choose(page, 'Airport', 'JFK');
}

async function noOverflow(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);
}

test.beforeEach(async ({ page }) => {
  await logIn(page);
});

test('manual entry: the plain form books a confirmed phone booking without calling the parser', async ({
  page,
}) => {
  // No AI call is made on this path at all.
  let parsed = false;
  await page.route('**/intake/parse', (route) => {
    parsed = true;
    return route.abort();
  });
  const name = `Manual ${Date.now().toString(36)}`;

  await page.getByRole('link', { name: 'Enter by hand' }).click();
  await expect(page.getByRole('heading', { name: 'New phone booking' })).toBeVisible();
  await fillTrip(page, name);

  // Code prices the trip and checks the calendar: JFK SUV flat rate plus 20% gratuity.
  await expect(page.getByText('Free at that time.')).toBeVisible();
  const quote = page.getByRole('definition').filter({ hasText: '$180.00' });
  await expect(quote).toBeVisible();

  // His price wins, and the form shows the difference.
  await page.getByLabel('Your price (optional)').fill('200');
  await expect(page.getByText('$20.00 more than the quote.')).toBeVisible();
  await page.getByRole('checkbox', { name: 'Send the customer a confirmation' }).uncheck();
  await noOverflow(page);
  await snap(page, 'manual-form');

  await page.getByRole('button', { name: 'Book' }).click();

  // Saved as confirmed, with no approval step, and his price shown.
  await expect(page.getByRole('heading', { name })).toBeVisible();
  // The detail screen has other live regions (the driver section), so pick the notice.
  await expect(page.getByRole('status').filter({ hasText: /^Booked/ })).toHaveText('Booked.');
  await expect(page.getByText('Confirmed', { exact: true })).toBeVisible();
  await expect(page.locator('.tags')).toContainText('Phone');
  await expect(page.locator('.owner-price')).toContainText('$200.00');
  expect(parsed).toBe(false);
  await snap(page, 'manual-booked');
});

test('AI failure: the form opens with the note kept and books by hand', async ({ page }) => {
  // No stub: the backend's mock LLM has nothing queued, so S-4's parser falls
  // back and answers 200 with `fallback: true`.
  const note = 'Ms. Jones, LGA Saturday morning, 2 bags';
  const name = `Fallback ${Date.now().toString(36)}`;

  await page.getByRole('textbox', { name: 'Quick add' }).fill(note);
  const parsed = page.waitForResponse('**/intake/parse');
  await page.getByRole('button', { name: 'Fill in the form' }).click();
  const parse = await parsed;
  expect(parse.status()).toBe(200);
  expect(await parse.json()).toMatchObject({ fields: {}, fallback: true });

  await expect(page.getByRole('heading', { name: 'New phone booking' })).toBeVisible();
  await expect(page.getByRole('status')).toContainText('Could not read the note automatically');
  await expect(page.getByLabel('Anything else we should know')).toHaveValue(note);
  await expect(page.getByLabel('Your name')).toHaveValue('');
  await noOverflow(page);
  await snap(page, 'ai-failure');

  await fillTrip(page, name);
  await page.getByRole('button', { name: 'Book' }).click();

  // The confirmation is on by default, and the mock email provider sends it.
  await expect(page.getByRole('heading', { name })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: /^Booked/ })).toHaveText(
    'Booked. Confirmation sent.',
  );
  await expect(page.getByText('Confirmed', { exact: true })).toBeVisible();
  await expect(page.getByText(note)).toBeVisible();
});

test('quick-add: the note pre-fills the form and marks what to check', async ({ page }) => {
  // The backend's mock LLM cannot be scripted from a browser, so the parse
  // answer is stubbed here, in the S-4 response shape.
  const name = `Quick ${Date.now().toString(36)}`;
  const quickDay = freeDay();
  await page.route('**/intake/parse', (route) =>
    route.fulfill({
      json: {
        fields: {
          name: { value: name, confidence: 0.95 },
          phone: { value: '+1 555 0199', confidence: 0.9 },
          trip_type: { value: 'airport', confidence: 0.9 },
          pickup: { value: '350 5th Ave, New York', confidence: 0.9 },
          pickup_at: { value: `${pickupAt(quickDay, 21)}:00-05:00`, confidence: 0.8 },
          passengers: { value: 4, confidence: 0.9 },
          vehicle_class: { value: 'suv', confidence: 0.45 },
          airport: { value: 'JFK', confidence: 0.95 },
        },
        missing: ['email'],
        unclear: ['vehicle_class'],
        fallback: false,
      },
    }),
  );

  await page
    .getByRole('textbox', { name: 'Quick add' })
    .fill(`${name}, JFK pickup at 9pm, 4 people, Escalade`);
  await snap(page, 'quick-add');
  await page.getByRole('button', { name: 'Fill in the form' }).click();

  await expect(page.getByRole('status')).toContainText('Filled in 8 fields from your note');
  await expect(page.getByLabel('Your name')).toHaveValue(name);
  await expect(page.getByLabel('Passengers')).toHaveValue('4');
  await expect(page.getByLabel('Date and time')).toHaveValue(pickupAt(quickDay, 21));
  await expect(page.locator('[data-field="vehicle_class"]')).toContainText('Check this');
  await expect(page.locator('[data-field="email"]')).toContainText('Not in your note');
  await expect(page.getByText('Free at that time.')).toBeVisible();
  await noOverflow(page);
  await snap(page, 'prefilled');

  // He fills the gap and books.
  await page.getByLabel('Email').fill('rider@example.com');
  await page.getByRole('button', { name: 'Book' }).click();
  await expect(page.getByRole('heading', { name })).toBeVisible();
  await expect(page.getByText('Confirmed', { exact: true })).toBeVisible();
});
