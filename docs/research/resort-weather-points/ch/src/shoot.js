const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1304, height: 900 }, deviceScaleFactor: 2 });
  await p.goto('file:///tmp/wp/board.html', { waitUntil: 'networkidle' });
  await p.screenshot({ path: '/tmp/wp/board.png', fullPage: true });
  await b.close();
})();
