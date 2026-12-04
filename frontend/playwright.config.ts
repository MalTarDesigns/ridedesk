import { defineConfig, devices } from '@playwright/test';

// Runs against a real backend seeded with `python -m ridedesk.cli seed-demo`.
// The backend is started by the caller (CI or by hand); Playwright starts the
// dev server, which proxies /v1 to RIDEDESK_API_URL, and a static server for
// the widget test pages.
const port = Number(process.env['E2E_PORT'] ?? 4200);
// The widget pages get their own origin, so the widget calls the API
// cross-origin, as it does on a business's website. The API allows this
// origin by default (RIDEDESK_CORS_DEV_ORIGINS).
const widgetPages = 'http://127.0.0.1:4300';

export default defineConfig({
  testDir: 'e2e',
  forbidOnly: !!process.env['CI'],
  retries: process.env['CI'] ? 1 : 0,
  reporter: process.env['CI'] ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: `http://localhost:${port}`,
    trace: 'retain-on-failure',
  },
  projects: [
    {
      // The owner uses his phone, so the test does too: 375px wide.
      name: 'phone',
      use: { ...devices['Desktop Chrome'], viewport: { width: 375, height: 812 }, isMobile: false },
    },
    {
      // Website visitors also book from a desktop, so the widget is checked there too.
      name: 'desktop',
      testMatch: 'widget.spec.ts',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 900 } },
    },
  ],
  webServer: [
    {
      command: `npx ng serve --port ${port}`,
      url: `http://localhost:${port}`,
      reuseExistingServer: !process.env['CI'],
      timeout: 120_000,
    },
    {
      // Serves frontend/, so the test pages load the built bundle from dist/.
      command: 'npm run build:widget && python3 -m http.server 4300 --bind 127.0.0.1',
      url: `${widgetPages}/projects/widget/test-pages/plain.html`,
      reuseExistingServer: !process.env['CI'],
      timeout: 120_000,
    },
  ],
});
