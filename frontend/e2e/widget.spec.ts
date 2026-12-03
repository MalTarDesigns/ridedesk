import { APIRequestContext, Locator, Page, expect, test } from '@playwright/test';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';

// playwright.config.ts serves frontend/ on its own origin. The test pages in
// the repo say BUSINESS_ID, so they stay plain HTML anyone can copy; the test
// writes copies with the demo business filled in, at the same folder depth so
// the script path still resolves.
const PAGES_ORIGIN = 'http://127.0.0.1:4300';
const SOURCE_PAGES = 'projects/widget/test-pages';
const FILLED_PAGES = 'dist/test-pages/widget';
// Where the pages' widget finds the API. The pages say localhost:8000.
const API_URL = process.env['E2E_API_URL'] ?? 'http://localhost:8000';
const EMAIL = process.env['E2E_OWNER_EMAIL'] ?? 'owner@example.com';
const PASSWORD = process.env['E2E_OWNER_PASSWORD'] ?? 'demo-password-123';
const SCREENSHOTS = process.env['E2E_SCREENSHOT_DIR'];

/** The demo business's id, found by logging in as its owner through the dashboard proxy. */
async function demoBusinessId(request: APIRequestContext): Promise<string> {
  const login = await request.post('/v1/auth/login', {
    data: { email: EMAIL, password: PASSWORD },
  });
  expect(login.status()).toBe(204);
  const me = await request.get('/v1/auth/me');
  return (await me.json()).business_id;
}

/** Opens a copy of a test page that embeds the widget for the demo business. */
async function openPage(page: Page, name: 'plain' | 'hostile', businessId: string) {
  const html = readFileSync(`${SOURCE_PAGES}/${name}.html`, 'utf8')
    .replace('business-id="BUSINESS_ID"', `business-id="${businessId}"`)
    .replace('api-url="http://localhost:8000"', `api-url="${API_URL}"`);
  mkdirSync(FILLED_PAGES, { recursive: true });
  writeFileSync(`${FILLED_PAGES}/${name}.html`, html);
  const config = page.waitForResponse((r) => r.url().endsWith('/public-config'));
  await page.goto(`${PAGES_ORIGIN}/${FILLED_PAGES}/${name}.html`);
  return config;
}

function widget(page: Page): Locator {
  return page.locator('ridedesk-booking-widget');
}

function pickupAt(days: number): string {
  const date = new Date(Date.now() + days * 24 * 60 * 60 * 1000);
  return `${date.toISOString().slice(0, 10)}T10:00`;
}

/** An airport run in a SUV: a $150 flat rate plus 20% gratuity in the demo config. */
async function fillTrip(form: Locator, name: string) {
  await form.getByLabel('Your name').fill(name);
  await form.getByLabel('Phone').fill('+1 555 0199');
  await form.getByLabel('Email').fill('rider@example.com');
  await form.getByLabel('Trip type').selectOption({ label: 'Airport transfer' });
  await form.getByLabel('Pickup address').fill('350 5th Ave, New York');
  await form.getByLabel('Drop-off address').fill('JFK Terminal 4');
  await form.getByLabel('Date and time').fill(pickupAt(5));
  await form.getByLabel('Passengers').fill('2');
  await form.getByLabel('Vehicle').selectOption({ label: 'Luxury SUV' });
  await form.getByLabel('Airport').selectOption('JFK');
}

async function snap(page: Page, name: string, project: string) {
  if (SCREENSHOTS) {
    await page.screenshot({ path: `${SCREENSHOTS}/s10-${name}-${project}.png`, fullPage: true });
  }
}

/** Computed styles that page CSS would change if it reached inside the widget. */
async function insideStyles(page: Page) {
  return widget(page).evaluate((host) => {
    const root = host.shadowRoot!;
    const pick = (selector: string) => {
      const style = getComputedStyle(root.querySelector(selector)!);
      return {
        fontFamily: style.fontFamily,
        fontSize: style.fontSize,
        color: style.color,
        backgroundColor: style.backgroundColor,
        letterSpacing: style.letterSpacing,
        textTransform: style.textTransform,
        lineHeight: style.lineHeight,
        padding: style.padding,
        margin: style.margin,
        border: style.border,
        display: style.display,
        transform: style.transform,
        height: style.height,
      };
    };
    const hostStyle = getComputedStyle(host);
    return {
      host: { padding: hostStyle.padding, border: hostStyle.border, display: hostStyle.display },
      // The widget's own height is left out: the page decides how wide it is,
      // so its text can wrap differently. Its parts must not change size.
      widget: { ...pick('.rd-widget'), height: undefined },
      title: pick('.rd-title'),
      label: pick('.rd-label'),
      input: pick('#rd-name'),
      select: pick('#rd-vehicle_class'),
      submit: pick('.rd-submit'),
    };
  });
}

test('a customer books through the widget embedded with one script tag', async ({
  page,
  request,
}, testInfo) => {
  const businessId = await demoBusinessId(request);
  const config = await openPage(page, 'plain', businessId);

  // The page has a single script tag, and the widget called the API from
  // another origin, which the API allowed by CORS.
  await expect(page.locator('script')).toHaveCount(1);
  const configResponse = await config;
  expect(configResponse.status()).toBe(200);
  expect(configResponse.headers()['access-control-allow-origin']).toBe(PAGES_ORIGIN);

  // The form comes from the business's config.
  const form = widget(page);
  await expect(form.getByRole('heading', { name: /^Book a ride with / })).toBeVisible();
  const name = `Widget Rider ${Date.now().toString(36)}`;
  await fillTrip(form, name);

  // An instant estimate from the pricing rules.
  await expect(form.getByText('Estimated total')).toBeVisible();
  await expect(form.locator('.rd-quote-total')).toContainText('$180.00');
  await snap(page, 'plain-estimate', testInfo.project.name);

  // No part of the page is wider than the screen.
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);

  await form.getByRole('button', { name: 'Request booking' }).click();
  await expect(form.getByRole('heading', { name: 'Request received' })).toBeFocused();
  const receipt = await form.getByText(/^Your booking number is [0-9A-F]{8}\.$/).textContent();
  await snap(page, 'plain-received', testInfo.project.name);

  // The owner has the request, waiting for approval.
  const bookings = await request.get(`/v1/businesses/${businessId}/bookings`);
  const booked = (await bookings.json()).find(
    (b: { fields: { name: string } }) => b.fields.name === name,
  );
  expect(booked).toMatchObject({ source: 'online', status: 'requested' });
  expect(receipt).toContain(booked.id.replaceAll('-', '').slice(0, 8).toUpperCase());
  expect(booked.quote.total).toBe('180.00');
});

test('styles do not leak into the widget or out of it', async ({ page, request }, testInfo) => {
  const businessId = await demoBusinessId(request);

  await openPage(page, 'plain', businessId);
  await expect(widget(page).getByRole('button', { name: 'Request booking' })).toBeVisible();
  const plain = await insideStyles(page);

  // Out: a page button sharing the widget's class name looks like any other page button.
  const pageButtons = await page.evaluate(() =>
    ['#reference-button', '#page-button'].map((selector) => {
      const style = getComputedStyle(document.querySelector(selector)!);
      return [style.backgroundColor, style.borderRadius, style.color, style.minHeight];
    }),
  );
  expect(pageButtons[1]).toEqual(pageButtons[0]);

  // In: under the hostile page's global CSS the widget computes the same styles.
  await openPage(page, 'hostile', businessId);
  await expect(widget(page).getByRole('button', { name: 'Request booking' })).toBeVisible();
  const hostile = await insideStyles(page);
  expect(hostile.host).toEqual({
    padding: '0px',
    border: '0px none rgb(0, 0, 0)',
    display: 'block',
  });
  expect(hostile).toEqual(plain);

  // Out, on the hostile page too: the page's own rules still apply to its own text.
  const title = await page.locator('#page-title').evaluate((el) => {
    const style = getComputedStyle(el);
    return [style.fontSize, style.color, style.textTransform];
  });
  expect(title).toEqual(['48px', 'rgb(255, 0, 255)', 'uppercase']);

  // And the widget still works there.
  await fillTrip(widget(page), 'Hostile Page Rider');
  await expect(widget(page).locator('.rd-quote-total')).toContainText('$180.00');
  await snap(page, 'hostile', testInfo.project.name);
});
