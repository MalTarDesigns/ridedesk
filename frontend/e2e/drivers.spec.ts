import { Page, expect, test } from '@playwright/test';

// The seed-demo owner. CI and local runs pass the same password to seed-demo.
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
// Set to a folder to save 375px screenshots of each screen as proof.
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];

/** The booking form's local time (no zone) `hours` from now, in the business's timezone. */
function localTimeIn(hours: number, timeZone: string): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(new Date(Date.now() + hours * 60 * 60 * 1000));
  const part = (type: string) => parts.find((p) => p.type === type)!.value;
  return `${part('year')}-${part('month')}-${part('day')}T${part('hour')}:${part('minute')}`;
}

async function snap(page: Page, name: string) {
  if (!SCREENSHOTS) return;
  // From the top, so the sticky header is not drawn halfway down a full-page shot.
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: `${SCREENSHOTS}/s7-${name}.png`, fullPage: true });
}

test('the owner adds a driver, finds the ride that needs one and assigns him in one tap', async ({
  page,
}) => {
  // page.request shares the browser's cookies, so this logs the page in too.
  const login = await page.request.post('/v1/auth/login', {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.status()).toBe(204);
  const me = await (await page.request.get('/v1/auth/me')).json();
  const tag = Date.now().toString(36);
  const rider = `Rita Soon ${tag}`;
  const driver = `Sam Rivera ${tag}`;

  // A ride three hours out: inside the 24 hour window, with no driver yet.
  const booked = await page.request.post(`/v1/businesses/${me.business_id}/bookings`, {
    data: {
      fields: {
        name: rider,
        phone: '+1 555 0142',
        email: 'rider@example.com',
        trip_type: 'airport',
        pickup: '350 5th Ave, New York',
        dropoff: 'JFK Terminal 4',
        airport: 'JFK',
        pickup_at: localTimeIn(3, me.timezone),
        passengers: 2,
        vehicle_class: 'suv',
      },
    },
  });
  expect(booked.status(), await booked.text()).toBe(201);

  // Settings, Drivers: add one.
  await page.goto('/bookings');
  await page.getByRole('tab', { name: 'Settings' }).click();
  await page
    .getByRole('navigation', { name: 'Settings sections' })
    .getByRole('link', { name: 'Drivers' })
    .click();
  await expect(page).toHaveURL(/\/settings\/drivers$/);
  await page.getByRole('button', { name: 'Add a driver' }).click();
  await expect(page.getByLabel('Name')).toBeFocused();
  await page.getByLabel('Name').fill(driver);
  await page.getByLabel('Phone').fill('+1 555 0101');
  await page.getByRole('button', { name: 'Save driver' }).click();
  const drivers = page.getByRole('list', { name: 'Drivers' });
  await expect(drivers.getByText(driver)).toBeVisible();
  await snap(page, 'drivers');

  // The list badges the ride, and the Unassigned filter keeps it.
  await page.getByRole('tab', { name: 'List' }).click();
  const card = page.getByRole('link', { name: new RegExp(rider) });
  await expect(card).toContainText('Needs a driver');
  await page.getByRole('radio', { name: 'Unassigned' }).click();
  await expect(page).toHaveURL(/unassigned=true/);
  await expect(card).toBeVisible();
  await snap(page, 'list-unassigned');

  // One tap on the driver assigns him, and the warning goes.
  await card.click();
  await expect(page.getByRole('heading', { name: rider })).toBeVisible();
  const summary = page.locator('.summary');
  await expect(summary).toContainText('Needs a driver');
  await expect(page.getByText('Not assigned yet')).toBeVisible();
  await snap(page, 'detail-needs-driver');
  await page.getByRole('radio', { name: driver }).click();
  await expect(page.getByRole('radio', { name: driver })).toBeChecked();
  await expect(summary).not.toContainText('Needs a driver');

  // Then one more tap sends him the ride details (the mock SMS adapter in dev and CI).
  await page.getByRole('button', { name: 'Send by text' }).click();
  await expect(page.getByText(`Ride details sent to ${driver} by text.`)).toBeVisible();
  await expect(page.getByText(/^Last sent .* by text\.$/)).toBeVisible();
  await snap(page, 'detail-assigned');

  // Nothing is wider than the phone.
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);

  // Back on the filtered list, the ride is no longer unassigned.
  await page.goBack();
  await expect(page).toHaveURL(/unassigned=true/);
  await expect(page.getByRole('list', { name: 'Upcoming bookings' })).toBeVisible();
  await expect(page.getByRole('link', { name: new RegExp(rider) })).toHaveCount(0);

  // Deactivating keeps the driver on the list, marked inactive.
  await page.goto('/settings/drivers');
  await page.getByRole('button', { name: `Deactivate ${driver}` }).click();
  await expect(page.getByRole('button', { name: `Reactivate ${driver}` })).toBeVisible();
  // He is still on the ride above, so the page says it needs someone else.
  await expect(page.getByText(`${driver} is still on 1 upcoming ride.`)).toBeVisible();
  await expect(drivers.getByText(driver)).toContainText('Inactive');
});
