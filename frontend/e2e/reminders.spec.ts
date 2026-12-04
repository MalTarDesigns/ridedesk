import { APIRequestContext, Locator, Page, expect, test } from '@playwright/test';

// The seed-demo owner. CI and local runs pass the same password to seed-demo.
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
// The backend's RIDEDESK_JOB_SECRET, as Cloud Scheduler would send it.
const JOB_SECRET = process.env['E2E_JOB_SECRET'] ?? 'e2e-job-secret';
// Set to a folder to save 375px screenshots of each screen as proof.
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];

/**
 * The screen scrolled to the reminders section, since the inbox above it can be
 * long on a shared backend. The offset keeps the heading below the sticky header.
 */
async function snap(page: Page, section: Locator, name: string) {
  if (!SCREENSHOTS) return;
  await section.evaluate((el) =>
    window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 112),
  );
  await page.screenshot({ path: `${SCREENSHOTS}/s14-${name}.png` });
}

/**
 * Book a ride due within the next day and confirm it. The pickup carries its
 * offset, so it is the same instant in any timezone. Reruns against the same
 * backend may find a time taken, so a few slots are tried.
 */
async function confirmedRideTomorrow(
  api: APIRequestContext,
  businessId: string,
  name: string,
  email: string,
): Promise<string> {
  for (let attempt = 0; attempt < 12; attempt++) {
    // 8 to 22 hours out: inside the reminder window, and clear of the drivers
    // test's ride three hours out, which this confirmed ride would block.
    const hours = 8 + Math.floor(Math.random() * 14);
    const minutes = Math.floor(Math.random() * 4) * 15;
    const pickup = new Date(Date.now() + (hours * 60 + minutes) * 60 * 1000);
    pickup.setUTCSeconds(0, 0);
    const booked = await api.post(`/v1/businesses/${businessId}/bookings`, {
      data: {
        fields: {
          name,
          phone: '+1 555 0142',
          email,
          trip_type: 'airport',
          pickup: '350 5th Ave, New York',
          airport: 'JFK',
          pickup_at: pickup.toISOString(),
          passengers: 2,
          vehicle_class: 'suv',
        },
      },
    });
    if (booked.status() === 409) continue;
    expect(booked.status(), await booked.text()).toBe(201);
    const id: string = (await booked.json()).id;
    const approved = await api.post(`/v1/businesses/${businessId}/bookings/${id}/approve`);
    if (approved.status() === 409) continue;
    expect(approved.status(), await approved.text()).toBe(200);
    return id;
  }
  throw new Error('no free time in the next day for a test ride');
}

test('the job writes reminders and the owner sends and skips them from the inbox', async ({
  page,
  request: api,
}) => {
  const login = await api.post('/v1/auth/login', { data: { email: EMAIL, password: PASSWORD } });
  expect(login.status()).toBe(204);
  const { business_id: businessId } = await (await api.get('/v1/auth/me')).json();
  const tag = Date.now().toString(36);
  const ada = `ada-${tag}@example.com`;
  const grace = `grace-${tag}@example.com`;
  await confirmedRideTomorrow(api, businessId, `Ada ${tag}`, ada);
  await confirmedRideTomorrow(api, businessId, `Grace ${tag}`, grace);

  // The scheduler's call: no secret is refused, the right one runs the job.
  expect((await api.post('/v1/jobs/reminders')).status()).toBe(401);
  const run = await api.post('/v1/jobs/reminders', {
    headers: { 'X-RideDesk-Job-Secret': JOB_SECRET },
  });
  expect(run.status(), await run.text()).toBe(200);
  expect((await run.json()).created).toBeGreaterThanOrEqual(2);
  // A second run reminds nobody twice.
  const again = await api.post('/v1/jobs/reminders', {
    headers: { 'X-RideDesk-Job-Secret': JOB_SECRET },
  });
  expect((await again.json()).created).toBe(0);

  await page.goto('/login');
  await page.getByLabel('Email').fill(EMAIL);
  await page.getByLabel('Password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(/\/bookings$/);
  await page.getByRole('tab', { name: 'Inbox' }).click();

  const section = page.getByRole('region', { name: 'Reminders to approve' });
  await expect(section).toBeVisible();
  const card = (email: string) => section.getByRole('listitem').filter({ hasText: `To ${email}` });
  await expect(card(ada)).toContainText(`Hi Ada ${tag}, this is a reminder of your ride on`);
  await expect(card(grace)).toBeVisible();
  await card(ada).scrollIntoViewIfNeeded();
  await snap(page, section, 'inbox-reminders');

  await card(ada).getByRole('button', { name: 'Send' }).click();
  await expect(section.getByRole('status')).toHaveText(`Reminder sent to ${ada}.`);
  await expect(card(ada)).toHaveCount(0);

  await card(grace).getByRole('button', { name: 'Skip' }).click();
  await expect(section.getByRole('status')).toHaveText('Reminder skipped.');
  await expect(card(grace)).toHaveCount(0);
  await snap(page, section, 'inbox-reminders-done');

  // Both are gone after a reload too: sent and skipped reminders do not come back.
  await page.reload();
  await expect(section).toBeVisible();
  await expect(card(ada)).toHaveCount(0);
  await expect(card(grace)).toHaveCount(0);
});
