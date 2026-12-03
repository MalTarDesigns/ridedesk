import { Page, expect, test } from '@playwright/test';

// The seed-demo owner, the same one login-and-list.spec.ts uses.
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
// Set to a folder to save 375px screenshots of each step as proof.
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];

async function snap(page: Page, name: string) {
  if (SCREENSHOTS)
    await page.screenshot({ path: `${SCREENSHOTS}/s17-${name}.png`, fullPage: true });
}

test('the owner finds a logged AI call, filters by status and reads its prompt', async ({
  page,
}) => {
  // page.request shares the browser's cookies, so this logs the page in too.
  const login = await page.request.post('/v1/auth/login', {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.status()).toBe(204);
  const { business_id: businessId } = await (await page.request.get('/v1/auth/me')).json();

  // The mock model has no reply queued, so the parse falls back and the
  // failed attempt is logged with status "error".
  const marker = `E2E ${Date.now().toString(36)}`;
  const parsed = await page.request.post(`/v1/businesses/${businessId}/intake/parse`, {
    data: { text: `${marker}: JFK pickup Friday 9pm, 4 people` },
  });
  expect(parsed.status(), await parsed.text()).toBe(200);
  expect((await parsed.json()).fallback).toBe(true);

  // The AI log is an owner tool under Settings, not a sixth top-level tab.
  await page.goto('/bookings');
  await page.getByRole('tab', { name: 'Settings' }).click();
  await page
    .getByRole('navigation', { name: 'Settings sections' })
    .getByRole('link', { name: 'AI log' })
    .click();
  await expect(page).toHaveURL(/\/settings\/ai-log$/);
  await expect(page.getByRole('heading', { name: 'AI log' })).toBeVisible();
  await expect(
    page.getByRole('list', { name: 'AI calls' }).getByRole('link').first(),
  ).toBeVisible();
  await snap(page, 'list');

  // The purpose filter offers every purpose the backend logs.
  await page.getByRole('combobox', { name: 'Purpose' }).click();
  await expect(page.getByRole('option')).toHaveText([
    'All',
    'Read a request',
    'Inbox suggestion',
    'Weekly summary',
  ]);
  await page.getByRole('option', { name: 'Read a request' }).click();
  await expect(page).toHaveURL(/purpose=intake_parse/);
  await page.getByRole('combobox', { name: 'Status' }).click();
  await page.getByRole('option', { name: 'Error', exact: true }).click();
  await expect(page).toHaveURL(
    /purpose=intake_parse.*status=error|status=error.*purpose=intake_parse/,
  );

  // Other specs log AI calls in parallel, so find this call by its prompt
  // through the API, then look for its card in the filtered list.
  const logged = await (
    await page.request.get(`/v1/businesses/${businessId}/ai-calls`, {
      params: { purpose: 'intake_parse', status: 'error', limit: 100 },
    })
  ).json();
  let callId = '';
  for (const item of logged.items) {
    const detail = await (
      await page.request.get(`/v1/businesses/${businessId}/ai-calls/${item.id}`)
    ).json();
    if (detail.input.user.includes(marker)) callId = item.id;
  }
  expect(callId).not.toBe('');
  // The link carries the filters along, so match the start of its address.
  const card = page.locator(`a.card[href^="/settings/ai-log/${callId}?"]`);

  await expect(card).toContainText('Read a request');
  await expect(card).toContainText('Error');
  // The mock reports no usage for a call that never replied.
  await expect(card).toContainText('unknown');
  for (const each of await page.getByRole('list', { name: 'AI calls' }).getByRole('link').all()) {
    await expect(each).toContainText('Read a request');
    await expect(each).toContainText('Error');
  }
  // The list never shows a prompt.
  await expect(page.getByText(marker)).toHaveCount(0);
  await snap(page, 'filtered');

  await card.click();
  await expect(page.getByRole('heading', { name: 'Read a request' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'User prompt' })).toContainText(marker);
  await expect(page.getByRole('region', { name: 'System prompt' })).toContainText('Never extract');
  await expect(page.getByText('No reply came back.')).toBeVisible();
  await expect(page.getByText('no mock response queued')).toBeVisible();
  await snap(page, 'detail');

  // "Back to the AI log" returns to the same filtered list.
  await page.getByRole('link', { name: 'Back to the AI log' }).click();
  await expect(page).toHaveURL(/\/settings\/ai-log\?/);
  await expect(page).toHaveURL(/status=error/);
  await expect(page).toHaveURL(/purpose=intake_parse/);
  await expect(card).toBeVisible();
});
