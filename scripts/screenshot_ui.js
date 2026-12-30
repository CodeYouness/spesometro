// Screenshot delle pagine principali dal server di sviluppo (`scripts/dev_ui.py`), solo per la
// verifica visiva: a 1280 e a 390 px, anche in scala di grigi (i quattro verdetti devono restare
// distinguibili senza colore). Uso: `node scripts/screenshot_ui.js [cartella] [url]`.
// Default: `.scratch/playwright/` e http://localhost:8080. Serve Playwright con Chromium.
const { chromium } = require('playwright');
const fs = require('fs');

const PAGINE = ['/', '/offerte', '/lista', '/magazzino', '/prezzi', '/chat', '/volantini', '/preferenze',
  '/revisione', '/scontrini', '/scontrini/carica', '/icona', '/privacy'];
const FORMATI = { desktop: { width: 1280, height: 900 }, telefono: { width: 390, height: 844 } };

(async () => {
  const cartella = process.argv[2] || '.scratch/playwright';
  const base = process.argv[3] || 'http://localhost:8080';
  fs.mkdirSync(cartella, { recursive: true });
  const browser = await chromium.launch();
  for (const [nome, viewport] of Object.entries(FORMATI)) {
    const pagina = await browser.newPage({ viewport });
    await pagina.goto(`${base}/login`);
    await pagina.screenshot({ path: `${cartella}/${nome}-login.png`, fullPage: true });
    await pagina.locator('input').nth(0).fill('demo@spesometro.invalid');
    await pagina.locator('input').nth(1).fill('dev');
    await pagina.keyboard.press('Enter');
    await pagina.waitForURL(`${base}/`);
    for (const percorso of PAGINE) {
      await pagina.goto(base + percorso);
      await pagina.waitForTimeout(2000);
      const file = `${cartella}/${nome}${percorso === '/' ? '-home' : percorso.replace(/\//g, '-')}`;
      await pagina.screenshot({ path: `${file}.png`, fullPage: true });
      await pagina.emulateMedia({ colorScheme: 'light' });
      await pagina.addStyleTag({ content: 'html{filter:grayscale(1)}' });
      await pagina.screenshot({ path: `${file}-grigio.png`, fullPage: true });
    }
    await pagina.close();
  }
  await browser.close();
})();
