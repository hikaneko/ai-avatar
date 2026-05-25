'use strict';

const http = require('http');
const puppeteer = require('puppeteer');

const PAGE_URL = 'http://localhost:3100';

function waitForServer(url, maxRetries = 30, intervalMs = 2000) {
  return new Promise((resolve, reject) => {
    let attempts = 0;
    const check = () => {
      http.get(url, (res) => {
        if (res.statusCode < 500) resolve();
        else retry();
        res.resume();
      }).on('error', retry);
    };
    const retry = () => {
      if (++attempts >= maxRetries) {
        reject(new Error(`${url} not ready after ${maxRetries} attempts`));
      } else {
        console.log(`Waiting for page server... (${attempts}/${maxRetries})`);
        setTimeout(check, intervalMs);
      }
    };
    check();
  });
}

(async () => {
  await waitForServer(PAGE_URL);
  console.log('Page server ready, launching Chrome (Xvfb + EGL)...');

  const browser = await puppeteer.launch({
    headless: 'new',
    args: [
      '--no-sandbox',
      '--disable-setuid-sandbox',
      '--disable-dev-shm-usage',
      '--use-gl=egl',
      '--use-angle=vulkan',
      '--disable-gpu-sandbox',
      '--ignore-gpu-blocklist',
      '--enable-webgl',
      '--autoplay-policy=no-user-gesture-required',
      '--disable-features=WebRtcHideLocalIpsWithMdns',
      '--disable-extensions',
    ],
    defaultViewport: { width: 640, height: 360 },
  });

  const page = await browser.newPage();

  page.on('console', (msg) => {
    const type = msg.type();
    const text = msg.text();
    if (type === 'error') console.error('[Chrome]', text);
    else console.log('[Chrome]', text);
  });
  page.on('pageerror', (err) => console.error('[Chrome pageerror]', err.message));

  await page.goto(PAGE_URL, { waitUntil: 'networkidle0', timeout: 120000 });
  console.log('Avatar page loaded, renderer running.');

  // Keep alive
  await new Promise(() => {});
})().catch((err) => {
  console.error('Renderer fatal:', err);
  process.exit(1);
});
