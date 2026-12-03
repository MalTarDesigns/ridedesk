import { defineConfig, devices } from '@playwright/test';

// Runs against a real backend seeded with `python -m ridedesk.cli seed-demo`.
// The backend is started by the caller (CI or by hand); Playwright starts the
// dev server, which proxies /v1 to RIDEDESK_API_URL.
const port = Number(process.env['E2E_PORT'] ?? 4200);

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
  ],
  webServer: {
    command: `npx ng serve --port ${port}`,
    url: `http://localhost:${port}`,
    reuseExistingServer: !process.env['CI'],
    timeout: 120_000,
  },
});
