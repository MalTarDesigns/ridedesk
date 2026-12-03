import { APIRequestContext, Page, expect, test } from '@playwright/test';

// The seed-demo owner. CI and local runs pass the same password to seed-demo.
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
// Set to a folder to save 375px screenshots of each screen as proof.
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];

async function snap(page: Page, name: string) {
  if (SCREENSHOTS) await page.screenshot({ path: `${SCREENSHOTS}/s8-${name}.png`, fullPage: true });
}

/**
 * A local pickup time far enough ahead, and spread out by `slot`, so reruns
 * against the same backend do not ask for a time an earlier run already holds.
 */
function pickupAt(base: number, slot: number): string {
  const date = new Date(Date.now() + (20 + ((base + slot * 3) % 300)) * 24 * 60 * 60 * 1000);
  return `${date.toISOString().slice(0, 10)}T${String(8 + slot * 3).padStart(2, '0')}:15`;
}

async function request(
  api: APIRequestContext,
  businessId: string,
  name: string,
  pickup: string,
  extra: Record<string, unknown> = {},
): Promise<string> {
  const response = await api.post(`/v1/businesses/${businessId}/bookings`, {
    data: {
      fields: {
        name,
        phone: '+1 555 0142',
        email: 'rider@example.com',
        trip_type: 'airport',
        pickup: '350 5th Ave, New York',
        airport: 'JFK',
        pickup_at: pickup,
        passengers: 2,
        vehicle_class: 'suv',
        ...extra,
      },
    },
  });
  expect(response.status(), await response.text()).toBe(201);
  return (await response.json()).id;
}

async function logIn(page: Page) {
  await page.goto('/login');
  await page.getByLabel('Email').fill(EMAIL);
  await page.getByLabel('Password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(/\/bookings$/);
}

test('the owner approves, edits then approves, and declines online requests', async ({
  page,
  request: api,
}) => {
  const login = await api.post('/v1/auth/login', { data: { email: EMAIL, password: PASSWORD } });
  expect(login.status()).toBe(204);
  const { business_id: businessId } = await (await api.get('/v1/auth/me')).json();
  const tag = Date.now().toString(36);
  const base = Math.floor(Math.random() * 1000);
  const ada = await request(api, businessId, `Ada ${tag}`, pickupAt(base, 0));
  // A note makes it unusual, so it asks the AI for a draft. The mock LLM has
  // nothing queued, so the draft is unavailable and the card says so.
  const grace = await request(api, businessId, `Grace ${tag}`, pickupAt(base, 1), {
    notes: 'We have six golf bags',
  });
  const alan = await request(api, businessId, `Alan ${tag}`, pickupAt(base, 2));

  await logIn(page);
  await page.getByRole('tab', { name: 'Inbox' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Inbox' })).toBeVisible();
  const card = (name: string) => page.getByRole('article', { name: `${name} ${tag}` });
  await expect(card('Ada')).toBeVisible();
  await expect(card('Ada')).toContainText('Confirmation sent on approval');
  await expect(card('Grace')).toContainText('No AI draft this time');
  await card('Ada').scrollIntoViewIfNeeded();
  await snap(page, 'inbox');

  // Nothing is wider than the phone.
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);

  // Approve as sent.
  await card('Ada').getByRole('button', { name: 'Approve' }).click();
  await expect(card('Ada')).toHaveCount(0);
  await expect(page.getByText(`Ada ${tag}: request approved. Confirmation sent.`)).toBeAttached();

  // Edit, then approve.
  await card('Grace').getByRole('button', { name: 'Edit' }).click();
  await card('Grace').getByLabel('Passengers').fill('3');
  await snap(page, 'edit');
  await card('Grace').getByRole('button', { name: 'Save and approve' }).click();
  await expect(card('Grace')).toHaveCount(0);

  // Decline, after confirming.
  await card('Alan').getByRole('button', { name: 'Decline' }).click();
  await card('Alan').getByRole('button', { name: 'Yes, decline' }).click();
  await expect(card('Alan')).toHaveCount(0);

  // The detail screen lists the confirmation approval sent.
  await page.goto(`/bookings/${ada}`);
  await expect(page.getByRole('heading', { level: 1, name: `Ada ${tag}` })).toBeVisible();
  const sent = page.getByRole('list', { name: 'Messages sent' });
  await expect(sent).toContainText('Confirmation');
  await expect(sent).toContainText('Sent');
  await expect(sent).toContainText('Email to rider@example.com');
  await page.getByRole('heading', { name: 'Messages' }).scrollIntoViewIfNeeded();
  await snap(page, 'detail-messages');

  // The API agrees.
  const booking = async (id: string) =>
    (await api.get(`/v1/businesses/${businessId}/bookings/${id}`)).json();
  const [approved, edited, declined] = await Promise.all([ada, grace, alan].map(booking));
  expect(approved.status).toBe('confirmed');
  expect(approved.approved_at).not.toBeNull();
  expect(edited.status).toBe('confirmed');
  expect(edited.fields.passengers).toBe(3);
  expect(declined.status).toBe('declined');
  expect(declined.first_response_at).not.toBeNull();
  expect(declined.approved_at).toBeNull();
});

test('an AI draft is shown as a suggestion and never sent', async ({ page, request: api }) => {
  // The mock LLM gives no draft, so this one serves a ready suggestion for the screen.
  const login = await api.post('/v1/auth/login', { data: { email: EMAIL, password: PASSWORD } });
  expect(login.status()).toBe(204);
  const { business_id: businessId } = await (await api.get('/v1/auth/me')).json();
  const posts: string[] = [];
  page.on('request', (r) => {
    if (r.method() === 'POST' && r.url().includes('/bookings/')) posts.push(r.url());
  });
  await page.route(`**/v1/businesses/${businessId}/inbox`, (route) =>
    route.fulfill({
      json: [
        {
          id: 'demo-1',
          business_id: businessId,
          source: 'online',
          status: 'requested',
          pickup_at: '2027-03-05T02:00:00Z',
          fields: { name: 'Mr. Smith', pickup: 'JFK Terminal 4', passengers: 8 },
          quote: { currency: 'USD', lines: [], total: '180.00' },
          currency: 'USD',
          owner_price: null,
          send_confirmation: false,
          needs_driver: false,
          flags: [{ key: 'large_group', reason: '8 passengers (flagged at 7 or more)' }],
          driver_id: null,
          created_at: '2027-03-01T15:00:00Z',
          first_response_at: null,
          approved_at: null,
          confirmation: {
            subject: 'Your ride on Thu, Mar 4 at 9:00 PM is confirmed',
            body: 'Hi Mr. Smith, your Luxury SUV is booked for Thu, Mar 4 at 9:00 PM.',
          },
          ai_suggestion: {
            status: 'ready',
            reply_withheld: null,
            reply:
              'Thanks, Mr. Smith. We can take all 8 of you from JFK on Thursday evening. ' +
              'How many golf bags should we plan room for?',
            flags: [{ key: 'special_request', reason: 'Golf bags need luggage space' }],
          },
        },
      ],
    }),
  );

  await logIn(page);
  await page.getByRole('tab', { name: 'Inbox' }).click();
  const card = page.getByRole('article', { name: 'Mr. Smith' });
  await expect(card.getByText('Suggestion', { exact: true })).toBeVisible();
  await expect(card).toContainText('Not sent.');
  await expect(card).toContainText('Suggested flags (not applied)');
  await card.getByText('AI draft reply').scrollIntoViewIfNeeded();
  await snap(page, 'suggestion');

  expect(posts).toEqual([]);
});
