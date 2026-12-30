// Prova della riduzione della foto nel browser (`stile/static/foto.js`, ADR 0045) sul server di
// sviluppo (`scripts/dev_ui.py`): solo immagini sintetiche, disegnate qui. A mano, non in CI.
// Uso: `node scripts/prova_foto.js [url]`, default http://localhost:8080. Esce con 1 se qualcosa
// non torna.
const { chromium } = require('playwright');

const CINQUE_MB = 5 * 1024 * 1024;
let errori = 0;
function controlla(nome, riuscito, visto) {
  if (!riuscito) errori += 1;
  console.log(`${riuscito ? 'ok ' : 'NO '} ${nome}: ${visto}`);
}

// Nel browser: un'immagine con delle righe, e che cosa ne fa `riduci`.
async function riduciSintetica({ larghezza, altezza, tipo }) {
  const tela = document.createElement('canvas');
  tela.width = larghezza;
  tela.height = altezza;
  const c = tela.getContext('2d');
  c.fillStyle = '#fff';
  c.fillRect(0, 0, larghezza, altezza);
  c.fillStyle = '#000';
  c.font = `${Math.round(larghezza / 25)}px monospace`;
  for (let y = 100; y < altezza; y += larghezza / 15) c.fillText(`PANE ${y | 0}   1,20`, 80, y);
  const dati = await new Promise((fatto) => tela.toBlob(fatto, tipo, 0.95));
  const prima = new File([dati], 'prova', { type: tipo });
  const dopo = await window.spesometroFoto.riduci(prima);
  const immagine = await createImageBitmap(dopo);
  return {
    stesso: dopo === prima, tipo: dopo.type, prima: prima.size, dopo: dopo.size,
    larghezza: immagine.width, altezza: immagine.height,
  };
}

(async () => {
  const base = process.argv[2] || 'http://localhost:8080';
  const browser = await chromium.launch();
  const pagina = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await pagina.goto(`${base}/login`);
  await pagina.locator('input').nth(0).fill('demo@spesometro.invalid');
  await pagina.locator('input').nth(1).fill('dev');
  await pagina.keyboard.press('Enter');
  await pagina.waitForURL(`${base}/`);
  await pagina.goto(`${base}/scontrini`);

  for (const [caso, attesa] of [
    [{ larghezza: 3000, altezza: 4000, tipo: 'image/jpeg' }, [1540, 2053]],
    [{ larghezza: 3000, altezza: 9000, tipo: 'image/jpeg' }, [1540, 4620]],
    [{ larghezza: 1170, altezza: 8858, tipo: 'image/png' }, null], // screenshot: parte com'è
  ]) {
    const r = await pagina.evaluate(riduciSintetica, caso);
    const misure = attesa || [caso.larghezza, caso.altezza];
    const giusto = r.larghezza === misure[0] && r.altezza === misure[1] && r.dopo <= CINQUE_MB
      && (attesa ? r.tipo === 'image/jpeg' && !r.stesso : r.stesso);
    controlla(`${caso.larghezza}x${caso.altezza} ${caso.tipo}`, giusto,
      `${r.larghezza}x${r.altezza} ${r.tipo}, ${r.prima} -> ${r.dopo} byte`);
  }

  const invariato = await pagina.evaluate(async () => {
    const file = new File(['non sono una foto'], 'x.jpg', { type: 'image/jpeg' });
    return (await window.spesometroFoto.riduci(file)) === file;
  });
  controlla('file che non è una foto', invariato, invariato ? 'parte com\'è' : 'cambiato');

  // Un caricamento intero, dai due tasti della pagina e da «Foto» nella barra.
  const foto = Buffer.from(await pagina.evaluate(async () => {
    const tela = document.createElement('canvas');
    tela.width = 3000;
    tela.height = 4000;
    const c = tela.getContext('2d');
    c.fillStyle = `hsl(${Date.now() % 360} 40% 90%)`; // diversa a ogni giro: niente doppioni
    c.fillRect(0, 0, 3000, 4000);
    c.fillStyle = '#000';
    c.font = '120px monospace';
    c.fillText(`PROVA ${Date.now()}`, 100, 400);
    return tela.toDataURL('image/jpeg', 0.95).split(',')[1];
  }), 'base64');
  let primoJob;
  for (const [nome, tasto] of [
    ['galleria', 'label:has(input:not([capture]))'],
    ['fotocamera della barra', 'footer label:has(input[capture])'],
  ]) {
    await pagina.goto(`${base}/scontrini`);
    await pagina.waitForTimeout(1500); // il collegamento di NiceGUI
    const [scelta] = await Promise.all([
      pagina.waitForEvent('filechooser'),
      pagina.locator(tasto).first().click(),
    ]);
    await scelta.setFiles({ name: 'IMG_1.jpg', mimeType: 'image/jpeg', buffer: foto });
    await pagina.waitForURL(/\/scontrini\/job\//, { timeout: 15000 }).catch(() => {});
    const job = pagina.url();
    // La stessa foto dalla barra riporta alla bozza già aperta.
    controlla(`caricamento da ${nome}`,
      job.includes('/scontrini/job/') && (primoJob === undefined || job === primoJob), job);
    primoJob ??= job;
  }
  await browser.close();
  process.exit(errori ? 1 : 0);
})();
