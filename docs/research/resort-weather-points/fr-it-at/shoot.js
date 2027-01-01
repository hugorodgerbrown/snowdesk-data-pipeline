const { chromium } = require('playwright');
(async () => { const b = await chromium.launch(); const p = await b.newPage({deviceScaleFactor:2, viewport:{width:1400,height:900}});
for (const c of ['FR','IT','AT']) { await p.goto('file:///tmp/fr/'+c+'.html'); await p.screenshot({path:'/tmp/fr/'+c+'.png', fullPage:true}); }
await b.close(); })();
