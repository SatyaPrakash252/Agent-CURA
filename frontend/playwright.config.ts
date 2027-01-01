import fs from 'node:fs';
import { defineConfig } from '@playwright/test';

const systemChrome = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';

export default defineConfig({
  testDir: './tests',
  timeout: 30000,
  use: {
    baseURL: 'http://127.0.0.1:3102',
    headless: true,
    launchOptions: fs.existsSync(systemChrome)
      ? { executablePath: systemChrome }
      : undefined,
  },
  webServer: {
    command: 'node tests/serve-harness.mjs',
    url: 'http://127.0.0.1:3102',
    reuseExistingServer: false,
    timeout: 60000,
  },
});
