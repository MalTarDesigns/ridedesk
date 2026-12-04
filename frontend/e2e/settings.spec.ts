import { APIRequestContext, Page, expect, test } from '@playwright/test';

// The seed-demo owner, as in login-and-list.spec.ts.
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];

async function snap(page: Page, name: string) {
  if (SCREENSHOTS) await page.screenshot({ path: `${SCREENSHOTS}/s9-${name}.png`, fullPage: true });
}

async function logIn(page: Page) {
  await page.goto('/login');
  await page.getByLabel('Email').fill(EMAIL);
  await page.getByLabel('Password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(/\/bookings$/);
}

/** A two-hour sedan charter at noon next month, priced by the public quote endpoint. */
async function sedanCharterTotal(request: APIRequestContext, businessId: string): Promise<string> {
  const day = new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
  const response = await request.post(`/v1/businesses/${businessId}/quotes`, {
    data: { vehicle_class: 'sedan', pickup_at: `${day}T12:00`, hours: 2 },
  });
  expect(response.status(), await response.text()).toBe(200);
  return (await response.json()).total;
}

test('the owner changes a price and a handle, and a rejected value changes nothing', async ({
  page,
  request,
}) => {
  const login = await request.post('/v1/auth/login', {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.status()).toBe(204);
  const { business_id: businessId } = await (await request.get('/v1/auth/me')).json();

  await logIn(page);
  // Each section is its own page, and nothing on any of them is wider than the phone.
  await page.getByRole('tab', { name: 'Settings' }).click();
  await expect(page).toHaveURL(/\/settings\/prices$/);
  const sections = [
    ['payments', 'Payment methods'],
    ['hours', 'Business hours'],
    ['messages', 'Messages'],
    ['prices', 'Prices'],
  ];
  for (const [path, heading] of sections) {
    await page.goto(`/settings/${path}`);
    await expect(page.getByRole('heading', { name: heading, level: 2 })).toBeVisible();
    await snap(page, `settings-${path}`);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, path).toBe(0);
  }

  // A new hourly rate, different on every run.
  const rate = 100 + (Date.now() % 50);
  await page.getByLabel('Luxury sedan per hour').fill(`${rate}.00`);
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByRole('status')).toHaveText('Settings saved.');

  // S-9.AC-3 end to end: the next quote uses the new rate (two hours, plus 20% gratuity).
  expect(await sedanCharterTotal(request, businessId)).toBe((rate * 2 * 1.2).toFixed(2));

  // A value the backend rejects is shown under its field, and nothing is saved.
  const gratuity = page.getByLabel('Gratuity', { exact: true });
  const savedGratuity = await gratuity.inputValue();
  await gratuity.fill('150');
  await page.getByLabel('Per mile').fill('9.99');
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByRole('alert')).toContainText('Nothing was saved');
  await expect(page.getByText('Input should be less than or equal to 100')).toBeVisible();
  await expect(gratuity).toBeFocused();
  await snap(page, 'field-error');

  await page.reload();
  await expect(page.getByLabel('Gratuity', { exact: true })).toHaveValue(savedGratuity);
  await expect(page.getByLabel('Per mile')).not.toHaveValue('9.99');
  await expect(page.getByLabel('Luxury sedan per hour')).toHaveValue(`${rate}.00`);

  // A new payment handle is kept too.
  await page.goto('/settings/payments');
  await page.getByLabel('Zelle handle').fill(`zelle-${rate}@example.com`);
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByRole('status')).toHaveText('Settings saved.');
  await page.reload();
  await expect(page.getByLabel('Zelle handle')).toHaveValue(`zelle-${rate}@example.com`);
});

test('a save from a tab with older settings is refused, not applied over the newer one', async ({
  page,
  context,
}) => {
  await logIn(page);
  const other = await context.newPage();
  await other.setViewportSize({ width: 375, height: 812 });
  await page.goto('/settings/prices');
  await other.goto('/settings/prices');
  await expect(page.getByRole('heading', { name: 'Prices' })).toBeVisible();
  await expect(other.getByRole('heading', { name: 'Prices' })).toBeVisible();

  // The first tab saves, so the second one now holds an older version.
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect(page.getByRole('status')).toHaveText('Settings saved.');

  await other.getByRole('button', { name: 'Save settings' }).click();
  await expect(other.getByRole('alert')).toContainText('changed in another tab');
  await snap(other, 'conflict');

  // Reloading picks up the latest version, and then the save goes through.
  await other.getByRole('button', { name: 'Reload settings' }).click();
  await other.getByRole('button', { name: 'Save settings' }).click();
  await expect(other.getByRole('status')).toHaveText('Settings saved.');
});

test('leaving a section with unsaved edits asks first, and staying keeps them', async ({
  page,
}) => {
  await logIn(page);
  await page.goto('/settings/prices');
  await page.getByLabel('Per mile').fill('4.75');
  const sections = page.getByRole('navigation', { name: 'Settings sections' });

  page.once('dialog', (dialog) => void dialog.dismiss());
  await sections.getByRole('link', { name: 'Business hours' }).click();
  await expect(page).toHaveURL(/\/settings\/prices$/);
  await expect(page.getByLabel('Per mile')).toHaveValue('4.75');

  page.once('dialog', (dialog) => void dialog.accept());
  await sections.getByRole('link', { name: 'Business hours' }).click();
  await expect(page).toHaveURL(/\/settings\/hours$/);
});
