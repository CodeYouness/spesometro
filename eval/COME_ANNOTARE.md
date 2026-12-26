# Come annotare il golden set

Il **golden set** è l'insieme congelato di annotazioni fatte a mano (scontrini e pagine di volantino) contro cui si misura l'estrazione. Va annotato prima di implementarla, altrimenti l'eval misurerebbe il modello contro se stesso. Questa pagina basta per annotare senza leggere il codice.

## Dove stanno i file

```text
eval/golden/
  testata.json          versione e data del golden set
  scontrini/<nome>.json un file per scontrino
  volantini/<nome>.json un file per pagina di volantino
data/                   le immagini: fuori da git
```

- Nel repo ci sono **solo le annotazioni**. Le immagini (scontrini veri e pagine di volantino) stanno in `data/`, ignorata da git, e non vanno mai committate (ADR 0007 e 0011). Nei file l'immagine è un percorso relativo dentro `data/`, per esempio `scontrini/a.jpg`.
- `testata.json` contiene `{"versione": "1", "data": "2026-11-25"}`. Ogni report cita questi due valori, quindi si cambia la versione quando il golden set cambia.
- Le annotazioni d'esempio di questa pagina sono **sintetiche** (nessun dato reale) e vivono in `eval/esempi/`, separate dal golden set reale.
- Il golden set del matching sta in `eval/golden/matching/`, con una testata propria (sezione «Golden set del matching»).

## Creare lo scheletro

```sh
uv run spesometro-eval scheletro scontrini/a.jpg                    # scontrino
uv run spesometro-eval scheletro raw/volantini/lidl/2026-11-01_2026-12-31_abc/page_001.webp --tipo pagina   # pagina di volantino
```

Il percorso dell'immagine è quello dentro `data/`; va bene anche copiato con `data/` davanti (o assoluto), il comando lo riporta dentro `data/`. Il comando scrive il file vuoto in `eval/golden/scontrini/` o `eval/golden/volantini/` e non sovrascrive un file esistente. Nome del file: per uno scontrino il nome dell'immagine (`a.json`); per una pagina catena, cartella del volantino e pagina (`lidl_2026-11-01_2026-12-31_abc_page_001.json`), perché `page_001.webp` c'è in ogni volantino. Per una pagina calcola anche lo `sha256`, dall'immagine in `data/` o, se manca, da `manifest.json`. Poi si completa a mano. Opzioni: `--golden` e `--data` per cambiare le cartelle.

## Esempio: scontrino

```json esempi/scontrino.json
{
  "immagine": "esempi/scontrino-sintetico.jpg",
  "contenuto": {
    "catena": "lidl",
    "data": "2026-11-02",
    "ora": "18:45",
    "totale": "10.09",
    "righe": [
      {"testo_grezzo": "LATTE PS UHT 1L", "quantita": "2", "prezzo": "2.58"},
      {"testo_grezzo": "BANANE", "quantita": "1.250", "prezzo": "2.31", "sconto": "0.31"},
      {"testo_grezzo": "PASTA SPAGHETTI 500G", "quantita": "3", "prezzo": "2.97"},
      {"testo_grezzo": "VUOTO A RENDERE", "quantita": "1", "prezzo": "-0.50"},
      {"testo_grezzo": "YOGURT BIANCO 2X125G", "quantita": "1", "prezzo": "3.54"}
    ],
    "sconti_scontrino": [
      {"descrizione": "BUONO SCONTO ESEMPIO", "importo": "0.50"}
    ]
  }
}
```

Gli importi sono stringhe decimali con il punto. `prezzo` è il totale della riga prima dello sconto; `quantita` è in pezzi o in kg. La somma deve tornare: Σ(`prezzo` − `sconto`) − Σ `sconti_scontrino` = `totale` (qui 2,58 + 2,00 + 2,97 − 0,50 + 3,54 − 0,50 = 10,09).

## Esempio: pagina di volantino

```json esempi/pagina_volantino.json
{
  "immagine": "esempio/pagina_sintetica.webp",
  "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
  "contenuto": {
    "offerte": [
      {
        "testo_grezzo": "Latte UHT parzialmente scremato 1 L",
        "prezzo_confezione": "1.09",
        "condizione": "nessuna",
        "marca": "Esempio",
        "confezione_quantita": "1",
        "confezione_unita": "L",
        "prezzo_unitario": "1.09",
        "unita": "L",
        "prezzo_barrato": "1.29",
        "sconto_dichiarato": null,
        "validita_da": "2026-11-02",
        "validita_a": "2026-11-08",
        "quantita_minima": null,
        "limite_pezzi": 6
      },
      {
        "testo_grezzo": "Pasta di semola 500 g, con carta fedeltà, 3 pezzi",
        "prezzo_confezione": "0.79",
        "condizione": "multi_acquisto",
        "marca": null,
        "confezione_quantita": "0.5",
        "confezione_unita": "kg",
        "prezzo_unitario": null,
        "unita": null,
        "prezzo_barrato": null,
        "sconto_dichiarato": "20",
        "validita_da": null,
        "validita_a": null,
        "quantita_minima": 3,
        "limite_pezzi": null
      }
    ]
  }
}
```

Obbligatori per ogni offerta: `testo_grezzo`, `prezzo_confezione`, `condizione`. Tutto il resto è facoltativo.

## Regole di annotazione

1. **La pagina si annota per intero.** Ogni offerta stampata sulla pagina entra nell'annotazione, anche se illeggibile o poco interessante: la recall e la precision (ADR 0015) hanno senso solo se l'elenco è completo.
2. **Un campo non stampato resta vuoto (`null`) e non si calcola mai.** Niente prezzo al kg ricavato a mente, niente validità dedotta dalla copertina: se la pagina non lo mostra, resta vuoto. La validità mancante sull'offerta viene ereditata dal volantino al salvataggio, non qui.
3. **Lo sconto di riga va sulla riga a cui si riferisce** (`sconto` di quella riga, come `BANANE` nell'esempio), così il prezzo pagato per quel prodotto è ricostruibile. Gli importi di sconto (`sconto` di riga e `importo` in `sconti_scontrino`) sono sempre positivi, anche se sullo scontrino sono stampati col segno meno.
4. **Un buono non legato a una riga è uno sconto di scontrino**: va in `sconti_scontrino`, non come riga.
5. **Resi e vuoti a rendere sono righe con `prezzo` negativo** (come `VUOTO A RENDERE`).
6. **Uno scontrino senza data o senza ora resta nel golden set**: `data` o `ora` a `null`. Resta obbligatorio il `totale`.
7. Nessun dato di pagamento, carta o fidelity: lo schema non ha i campi e non vanno scritti da nessuna parte.

Se un valore esce dai limiti dello schema (prezzo di riga tra −100 e 500 €, totale tra 0 e 2.000 €, data non futura, ecc.) il file viene rifiutato: un valore fuori limite quasi sempre è un errore di battitura.

## Regole delle pagine di volantino

Valgono in più delle regole 1 e 2 sopra, e sono le stesse che il prompt `volantino-v3` dà al modello.

- **La confezione va nell'unità base** (kg, L o pezzo): 500 g si annota `confezione_quantita` 0,5 e `confezione_unita` `kg`.
- **Con due pesi stampati** («210 g / sgocc. 120 g») nella confezione va quello a cui si riferisce `prezzo_unitario`, di solito il peso sgocciolato (0,12 kg). Altrimenti i prezzi non tornano e l'offerta viene scartata (ADR 0018).
- **`testo_grezzo` è il nome del prodotto** come stampato (stessa grafia e maiuscole della pagina), senza la marca (va in `marca`), senza peso, formato o numero di pezzi (vanno nella confezione), senza prezzi e senza diciture promozionali («L'ETTO», «OFFERTA Family», «Sottocosto», «-28%», «Con Lidl Plus», «Pezzi: 85.392», «100% italiano»). Restano le parole che qualificano il prodotto («senza lattosio», «grattugiato», «alta qualità», DOP, IGP).
- **`prezzo_unitario` è quello stampato**, con la sua unità (`unita`): non si ricava dal prezzo della confezione. Nel campo va solo il numero, con il punto decimale e senza unità né «€» (4,90 €/kg si annota 4.90).
- **Le offerte riservate ai titolari di carta o ai soci** (Lidl Plus, Family di Eurospin, soci Coop) hanno condizione `carta_fedelta`.
- **3×2, «il secondo a metà prezzo» e simili** hanno condizione `multi_acquisto` con `quantita_minima`; il prezzo unitario effettivo a quella quantità si annota solo se è stampato.
- **`sconto_dichiarato` è la percentuale stampata** (35 per «-35%»), non calcolata.

## Golden set del matching

Misura il matching: per ogni riga degli scontrini del golden set dice a quale prodotto e a quale gruppo appartiene, più 50 coppie di righe «stesso gruppo sì/no» (ADR 0021). Ha una testata propria con la sua versione: il golden set dell'estrazione non cambia versione quando cambia il matching.

```text
eval/golden/matching/
  testata.json           versione, data, precompilato, limiti
  scontrini/<nome>.json  le etichette di uno scontrino: stesso nome del file in eval/golden/scontrini/
  coppie.json            le 50 coppie
```

- **Una etichetta per riga**, nell'ordine dello scontrino: `riga` è la posizione contando da 1 e `testo_grezzo` è ripetuto uguale allo scontrino, così un disallineamento viene segnalato.
- **Etichetta di prodotto e di gruppo** (`prodotto`, `gruppo`): stringhe stabili scelte dall'annotatore, minuscole, cifre e trattini (`latte-ps-uht-1l`, `latte-ps-uht`). Contano solo uguaglianze e differenze: il nome non viene confrontato con quello che crea la pipeline.
- **Il prodotto non dipende dalla catena**: lo stesso articolo comprato in due catene ha la stessa etichetta. Righe uguali nello stesso scontrino o in scontrini diversi hanno la stessa etichetta.
- **Il gruppo è il bisogno**: marche, gusti e formati diversi dello stesso bisogno sono prodotti diversi nello stesso gruppo, se si misurano nella stessa unità (kg, L, pezzo). Un prodotto sta in un solo gruppo in tutto il golden set.
- **«Non prodotto»** (`"non_prodotto": true`, senza prodotto né gruppo) solo per sacchetti, shopper, borse, cauzioni e vuoti a rendere. Un reso di un prodotto (prezzo negativo) è un prodotto come gli altri; un articolo non alimentare comprato al supermercato anche.
- **`dubbio`**: facoltativo, dice perché l'etichetta è incerta. Chi verifica parte da lì.

```json esempi/matching.json
{
  "righe": [
    {"riga": 1, "testo_grezzo": "LATTE PS UHT 1L", "prodotto": "latte-ps-uht-1l", "gruppo": "latte-ps-uht"},
    {"riga": 2, "testo_grezzo": "BANANE", "prodotto": "banane", "gruppo": "banane"},
    {"riga": 3, "testo_grezzo": "PASTA SPAGHETTI 500G", "prodotto": "spaghetti-500g", "gruppo": "spaghetti"},
    {"riga": 4, "testo_grezzo": "VUOTO A RENDERE", "non_prodotto": true},
    {"riga": 5, "testo_grezzo": "YOGURT BIANCO 2X125G", "prodotto": "yogurt-bianco-2x125g", "gruppo": "yogurt-bianco", "dubbio": "Intero o magro? Il testo non lo dice."}
  ]
}
```

Le etichette dello scontrino d'esempio (`esempi/scontrino.json`, quindi il file si chiamerebbe `matching/scontrini/scontrino.json`).

**Le coppie** puntano a due righe con nome dello scontrino (senza `.json`), posizione e `testo_grezzo`, e dicono se stanno nello stesso gruppo:

```json esempi/coppie_matching.json
{
  "coppie": [
    {
      "a": {"scontrino": "scontrino", "riga": 1, "testo_grezzo": "LATTE PS UHT 1L"},
      "b": {"scontrino": "scontrino", "riga": 5, "testo_grezzo": "YOGURT BIANCO 2X125G"},
      "stesso_gruppo": false
    },
    {
      "a": {"scontrino": "scontrino", "riga": 3, "testo_grezzo": "PASTA SPAGHETTI 500G"},
      "b": {"scontrino": "scontrino", "riga": 2, "testo_grezzo": "BANANE"},
      "stesso_gruppo": false
    }
  ]
}
```

- Sono **esattamente 50**, circa metà «sì» e metà «no», tutte diverse (anche a parti invertite) e solo tra righe di prodotto.
- Servono i **casi difficili**: lo stesso bisogno in due catene, marche o formati diversi dello stesso bisogno, righe simili di bisogni diversi («BOCC.GATTO IN GEL» e «BOCCONCINI MELANZANE»). Pochi casi facili (righe identiche) bastano.
- `stesso_gruppo` deve concordare con le etichette di gruppo delle due righe: se cambi un gruppo, correggi anche le coppie che lo toccano.
- Anche una coppia può avere un `dubbio`.

**Testata.** `matching/testata.json` ha `versione`, `data`, `precompilato` e `limiti`. `precompilato` è vero finché le etichette proposte da un modello non sono state verificate a mano sugli scontrini; dopo la verifica diventa falso, la data è quella della verifica e i `dubbio` risolti si tolgono. I `limiti` finiscono nel report del matching. Si cambia la versione quando cambiano etichette o coppie dopo la verifica.

## Controllare le annotazioni

```sh
uv run spesometro-eval valida
```

Controlla la testata e valida ogni file; se un file è sbagliato il messaggio nomina il file e il campo (`ERRORE`, uscita con codice 1). Su una macchina senza `data/` la validazione funziona lo stesso: gli avvisi (`AVVISO`, su stderr) non fermano nulla.

Se c'è `eval/golden/matching/`, controlla anche il golden set del matching: ogni scontrino ha le sue etichette e ogni etichetta il suo scontrino, nessuna riga manca o è in più, `testo_grezzo` coincide, un prodotto ha un solo gruppo, le coppie sono 50, puntano a righe di prodotto esistenti e concordano con i gruppi.

## Produrre il report

```sh
uv run spesometro-eval report --predizioni <cartella> [--soglia 0.6] [--out eval/reports]
```

Legge il golden set e le predizioni salvate in `<cartella>` (stessa forma delle annotazioni, più modello, versione del prompt, costo e tempo), scrive `report-golden-<versione>-<data>.md` e ne stampa il percorso. Non chiama nessun modello. Il report riporta versione e data del golden set, criteri e soglia di somiglianza; per le pagine mostra precision e recall con il criterio che decide il gate (prodotto e `prezzo_confezione` identico al centesimo, ADR 0015) accanto al criterio severo (accoppiamento massimo a parte, solo coppie con tutti i campi uguali, `testo_grezzo` carattere per carattere compreso). Una pagina o uno scontrino annotato senza predizione per un modello conta come estrazione vuota: pesa su recall, accuratezza e cifre errate, e il report dice «valutate n su m». Negli scontrini un refuso nel testo di una riga la conta come mancante più inventata.

Gli avvisi compaiono su stderr e in fondo al report, sezione "Avvisi":

- **immagine mancante**: l'immagine non è in `data/` (normale su una macchina senza dati privati); l'annotazione è comunque valutata.
- **`manifest.json` assente, o pagina non presente nel manifest**: lo `sha256` non è stato verificato.
- **`sha256` diverso**: l'annotazione dichiara un'impronta diversa da quella del manifest. La pagina in `data/` è cambiata o l'annotazione è associata alla pagina sbagliata: controllare l'immagine prima di fidarsi delle metriche.
- **predizione senza annotazione**: esiste una predizione per un'immagine che nel golden set non c'è.
