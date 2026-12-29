// La foto dello scontrino nel telefono, prima di partire (ADR 0007, precisazione del 29/12):
// larghezza portata a 1540 px al più, mai l'altezza, e JPEG; se il ridisegno pesa di più, no. Il ridisegno toglie anche posizione
// e modello del telefono. Se qualcosa non riesce parte il file com'è: decide il server.
// Lo usa `salvataggio/foto.py`; si prova nel browser con `scripts/prova_foto.js`.
window.spesometroFoto = (() => {
  const LARGHEZZA_MASSIMA = 1540; // `LATO_MAX_PX` di `riduzione_immagine.py` (un test li confronta)
  const PESO_MASSIMO = 5 * 1024 * 1024; // `DIMENSIONE_MASSIMA_BYTE` di `caricamento.py` (idem)
  const PIXEL_MASSIMI = 16000000; // il canvas su iPhone
  const TEMPO_MASSIMO_MS = 15000;
  const TIPI_AMMESSI = ['image/jpeg', 'image/png', 'image/webp'];

  function decodifica(file) {
    return new Promise((riuscita, fallita) => {
      const indirizzo = URL.createObjectURL(file);
      const immagine = new Image(); // rispetta l'orientamento della foto
      immagine.onload = () => riuscita({ immagine, libera: () => URL.revokeObjectURL(indirizzo) });
      immagine.onerror = () => {
        URL.revokeObjectURL(indirizzo);
        fallita(new Error('immagine non leggibile'));
      };
      immagine.src = indirizzo;
    });
  }

  const inJpeg = (tela, qualita) => new Promise((fatto) => tela.toBlob(fatto, 'image/jpeg', qualita));

  async function ridisegna(file) {
    const { immagine, libera } = await decodifica(file);
    try {
      const siPuoMandare = TIPI_AMMESSI.includes(file.type) && file.size <= PESO_MASSIMO;
      if (siPuoMandare && immagine.naturalWidth <= LARGHEZZA_MASSIMA) return file;
      const larghezza = Math.min(immagine.naturalWidth, LARGHEZZA_MASSIMA);
      const altezza = Math.round((immagine.naturalHeight * larghezza) / immagine.naturalWidth);
      if (larghezza * altezza > PIXEL_MASSIMI) return file;
      const tela = document.createElement('canvas');
      tela.width = larghezza;
      tela.height = altezza;
      const disegno = tela.getContext('2d');
      disegno.fillStyle = '#FFFFFF';
      disegno.fillRect(0, 0, larghezza, altezza);
      disegno.imageSmoothingQuality = 'high';
      disegno.drawImage(immagine, 0, 0, larghezza, altezza);
      let ridotta = await inJpeg(tela, 0.9);
      if (ridotta && ridotta.size > PESO_MASSIMO) ridotta = await inJpeg(tela, 0.75);
      if (!ridotta || ridotta.size > PESO_MASSIMO) return file;
      if (siPuoMandare && file.size < ridotta.size) return file;
      return new File([ridotta], 'scontrino.jpg', { type: 'image/jpeg' });
    } finally {
      libera();
    }
  }

  // Il file da mandare: ridotto, o lo stesso di prima. Non fallisce mai.
  async function riduci(file) {
    let sveglia;
    const troppoTempo = new Promise((basta) => {
      sveglia = setTimeout(() => basta(file), TEMPO_MASSIMO_MS);
    });
    try {
      return await Promise.race([ridisegna(file), troppoTempo]);
    } catch {
      return file;
    } finally {
      clearTimeout(sveglia);
    }
  }

  // `uploader` e `fascia` sono gli id degli elementi NiceGUI, passati da Python; `runMethod` e
  // `getHtmlElement` sono le funzioni globali di NiceGUI.
  async function scelta(input, uploader, fascia) {
    const file = input.files[0];
    if (!file) return;
    getHtmlElement(fascia).dataset.attiva = '';
    const daMandare = await riduci(file);
    input.value = ''; // la stessa foto si può scegliere di nuovo
    runMethod(uploader, 'reset', []);
    runMethod(uploader, 'addFiles', [[daMandare]]);
  }

  function finito(fascia) {
    const elemento = getHtmlElement(fascia);
    if (elemento) delete elemento.dataset.attiva;
  }

  // Tornando indietro Safari rimette la pagina com'era: la fascia no.
  window.addEventListener('pageshow', (evento) => {
    if (!evento.persisted) return;
    document.querySelectorAll('.sc-invio-foto').forEach((fascia) => delete fascia.dataset.attiva);
  });

  return { riduci, scelta, finito };
})();
