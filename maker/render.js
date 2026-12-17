// node render.js <base>  -> reads <base>.html, <base>.header.html, <base>.footer.html, writes <base>.pdf
const { chromium } = require('playwright');
const fs = require('fs');
(async () => {
  const base = process.argv[2];
  const b = await chromium.launch();
  const p = await b.newPage();
  await p.goto('file://' + base + '.html', { waitUntil: 'load' });
  await p.pdf({ path: base + '.pdf', format: 'A4', printBackground: true, displayHeaderFooter: true,
    headerTemplate: fs.readFileSync(base + '.header.html', 'utf8'), footerTemplate: fs.readFileSync(base + '.footer.html', 'utf8'),
    margin: { top: '26mm', bottom: '20mm', left: '16mm', right: '16mm' } });
  await b.close();
})();
