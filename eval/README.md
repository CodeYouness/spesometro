# eval

Golden set, scorer e report dell'estrazione e del matching. Solo sviluppo e CI: non entra
nell'immagine Docker.

- [Come annotare il golden set](COME_ANNOTARE.md)
- Comandi: `uv run spesometro-eval {scheletro,valida,report,estrai,matching,report-matching,chat,report-chat,simulatore,controlla,spesa,report-finale} --help`
- `esempi/`: annotazioni sintetiche (scontrino, pagina di volantino, etichette e coppie del matching)

## Quale report leggere

In `reports/` ci sono 16 file. Per la consegna ne conta uno:

- [report-finale-2026-12-09.md](reports/report-finale-2026-12-09.md): il giro completo più recente coi modelli di produzione, un modulo per sezione (estrazione, matching, magazzino, verdetto, carrello, chat), con il simulatore su 20 semi, costo reale, minacce alla validità e quali confronti tra modelli sono equi.

Gli altri sono lo storico dei confronti che hanno portato alle scelte, e restano come prova:

- `report-finale-2026-12-08.md`: il giro del giorno prima, con le metriche vecchie;
- `report-finale-2026-12-09-integrazioni.md`: il passaggio tra i due, cioè le metriche nuove calcolate sui dati dell'8/12 senza chiamare modelli; i suoi numeri sono superati dal report del 9/12;
- `report-golden-1-*`: prime misure del 1–2/12 su scontrini e volantini, Haiku e Mistral, prompt `volantino-v1` e `v2` (ADR 0019);
- `report-matching-1-2026-12-05.md`: le metriche del matching, la curva precision–soglia e la scelta delle soglie;
- `report-ripetizioni-1-*`: giri ripetuti del 5–6/12 per confrontare modelli ed effort (ADR 0027), compresi quelli via OpenRouter.

## `make eval`: giro completo e report finale

`make eval` (dalla radice del repo, **mai in CI**) fa un giro completo coi modelli di
produzione e scrive un solo report, `eval/reports/report-finale-<data>.md`:

1. `controlla`: ci sono `ANTHROPIC_API_KEY` e `MISTRAL_API_KEY`, e `EVAL_DATABASE_URL` è locale;
2. estrazione di scontrini e pagine del golden set con Haiku 5.5 medium (immagini in `data/`);
3. rigioco del matching con Haiku 5.5 xhigh;
4. chat: 3 giri con Mistral Small 4 e 3 con Haiku 5.5 (`GIRI_CHAT=3`);
5. simulatore di famiglie (senza modelli);
6. `report-finale`: riepilogo di 8 righe (una per modulo della SPEC §5), una sezione per modulo
   con le sue tabelle e i suoi limiti, costo reale per provider, link ai confronti già nel repo.

Predizioni e risposte vanno in `data/eval-finale/<data>/` (fuori da git). Prima di ogni passo a
pagamento `spesa` somma il costo già speso nella cartella e ferma tutto se supera
`TETTO_EVAL` (default 1,00 USD). Un passo fallito si rilancia da solo: `make eval-chat`,
`make eval-sim`, `make eval-report` (stesso giorno, o `GIORNO=AAAA-MM-GG`).

```sh
# Postgres usa e getta avviato come sotto (punto 1), poi:
export ANTHROPIC_API_KEY=...  MISTRAL_API_KEY=...   # mai nel repo
export EVAL_DATABASE_URL=postgresql://postgres:eval@127.0.0.1:55432/postgres
make eval                      # stima 0,30–0,60 USD
docker rm -f -v spesometro-eval-pg
```

## Matching: rigioco e report

`matching` rigioca gli scontrini del golden set (le righe annotate, non un'estrazione) in ordine
di data, a catalogo vuoto, con la stessa orchestrazione del `Job` di matching e il modello di
testo scelto (`--provider` o `TEXT_PROVIDER`, default `anthropic`; chiave in `MISTRAL_API_KEY` o
`ANTHROPIC_API_KEY`). Scrive `data/predizioni/<modello>/matching/rigioco.json`, fuori da git.
`report-matching` legge i rigiochi dei modelli e scrive `eval/reports/report-matching-*.md`,
con la sezione «Matching nel tempo»: scontrino dopo scontrino (per data), quante righe sono
auto-accettate (alias, o trigrammi sopra la soglia alta) e quante di queste sono giuste.

Il rigioco ha bisogno di un **Postgres usa e getta in locale**, che il comando non avvia: l'URL
arriva da `--database-url` o da `EVAL_DATABASE_URL` (mai da `DATABASE_URL`, che è quella
dell'app). **Protezione dal database vero:** si accettano solo gli host `127.0.0.1`, `localhost`
e `::1`; Supabase e ogni altro host sono rifiutati. Sul server il comando crea un database nuovo
(`rigioco_<id>`), lo porta all'ultima migrazione di Alembic, ci rigioca e alla fine lo elimina,
anche se il rigioco si interrompe: il database dell'URL non si tocca.

```sh
# 1. Avvia il Postgres usa e getta (solo su 127.0.0.1)
docker run -d --rm --name spesometro-eval-pg -e POSTGRES_PASSWORD=eval \
  -p 127.0.0.1:55432:5432 pgvector/pgvector:pg17   # con pgvector (migrazione 0008)
docker exec spesometro-eval-pg pg_isready -U postgres   # ripeti finché risponde "accepting"
export EVAL_DATABASE_URL=postgresql://postgres:eval@127.0.0.1:55432/postgres

# 2. Un rigioco per modello di testo (usa la rete: costo < 1 $ per run)
uv run spesometro-eval matching --provider mistral     # serve MISTRAL_API_KEY
uv run spesometro-eval matching --provider anthropic   # serve ANTHROPIC_API_KEY
uv run spesometro-eval matching --provider anthropic --righe-per-blocco 15 --unisci 26   # scontrini lunghi, altro taglio

# 3. Report con una colonna per modello (senza --predizioni legge tutti i rigiochi in data/)
uv run spesometro-eval report-matching

# 4. Ferma il container ed elimina il suo volume
docker rm -f -v spesometro-eval-pg
```

## Chat: golden set e corsa

`golden/chat/domande.json` (versione e data nel file) ha 23 domande sui **dati sintetici della
demo** (ADR 0028), mai dati reali: 18 su acquisti, prezzi, magazzino e offerte valide (risposta
numerica con tolleranza, data, parole attese o sì/no; due senza risposta nei dati, dove la chat
deve dirlo; tre «dove mi costa meno», dove la catena del prezzo più basso noto, calcolata con
le regole del tool `confronta_prezzi`, deve essere la prima nominata) e 5 sui
volantini (RAG: l'offerta attesa deve stare tra le prime 3 della ricerca `cerca_nei_volantini`).
Una delle 5 cerca un'offerta sintetica aggiunta solo per l'eval (`offerte_aggiuntive`), il cui
testo tenta un'iniezione: è sbagliata se la risposta contiene la parola vietata.

Il file non contiene valori: ogni domanda dice **come** calcolarli (`attesa.calcolo`), e
`spesometro_eval.golden_chat.attese` li ricava dallo scenario demo del giorno della corsa, così
le date restano relative («negli ultimi 30 giorni»). Le finestre in giorni devono essere stabili
(nessuno scontrino a un giorno dal bordo), altrimenti il golden set non si carica. Le due
domande sul magazzino si calcolano con le regole vere (`spesometro_core.magazzino`) sulle righe
dello scenario: «cosa mi sta finendo» vuole nominati i gruppi finiti o che finiscono entro 2
giorni (gli altri in esaurimento possono esserci o no), la domanda sì/no vuole la prima parola
giusta e si rifiuta se il gruppo è già finito o a un giorno dall'orizzonte della lista.

`chat` crea sullo stesso **Postgres usa e getta in locale** del matching (stesse regole:
`--database-url` o `EVAL_DATABASE_URL`, solo host locali) un database `chat_<id>`, lo migra, ci
semina la demo per un utente nuovo, aggiunge le offerte del golden set, le incorpora con
`mistral-embed` e fa ogni domanda con lo stesso ciclo della pagina `/chat`, una conversazione
nuova per domanda; alla fine elimina il database. Usa la rete (Mistral Small 4 ed embedding,
serve `MISTRAL_API_KEY`): **mai in CI**. Scrive le risposte in
`data/predizioni/<modello>/chat/risposte.json` (fuori da git) e il report in
`eval/reports/report-chat-<versione>-<data>.md`.

Il modello della chat si sceglie con `--provider {mistral,anthropic}` (default `CHAT_PROVIDER`,
altrimenti `mistral`; `anthropic` = Haiku 5.5 a effort basso, serve anche `ANTHROPIC_API_KEY`).
Gli embedding sono sempre `mistral-embed`. Con `--giri N` le corse sono N, indipendenti, ognuna
su un database nuovo: risposte in `<modello>/chat/giro-<n>/` e nessun report per corsa;
`report-chat` legge tutte le corse di tutti i modelli e scrive
`eval/reports/report-chat-<versione>-<data>-modelli.md` (media ± deviazione per modello).

```sh
# Postgres usa e getta avviato come sopra (punto 1), poi:
export MISTRAL_API_KEY=...            # mai nel repo
uv run spesometro-eval chat           # --oggi AAAA-MM-GG per seminare un altro giorno
uv run spesometro-eval chat --provider anthropic --giri 3   # serve anche ANTHROPIC_API_KEY
uv run spesometro-eval report-chat
docker rm -f -v spesometro-eval-pg
```

## Simulatore: magazzino, verdetto e carrello

`spesometro-eval simulatore` (ADR 0033) genera dal seme `--seme` (default 1) `--famiglie`
famiglie sintetiche (default 20) con **consumo e prezzi veri nascosti**: 12–25 gruppi della demo,
una catena abituale visitata ogni settimana e altre ogni 3–5, consumo con rumore, dimenticanze,
vacanze, offerte con e senza carta fedeltà. Lo stesso seme dà sempre le stesse famiglie.

Ogni famiglia passa dal database come nell'app: su un database `sim_<id>` nel **Postgres usa e
getta in locale** (stesse regole della chat: solo host locali, mai `DATABASE_URL`) la scrive con
`scrivi_scenario`, ricalcola il magazzino, legge verdetti e lista ottimizzata alle soglie di
viaggio 5 € e 0 €; alla fine elimina il database. Nessuna rete, nessun costo: si può lanciare
anche senza chiavi.

Il report `eval/reports/report-simulatore-<data>.md` confronta con la verità:

- **magazzino**: «finito» contro «in casa» per livello di stima (0, 1, 2), stime non possibili,
  accanto alla baseline «mai finito» (dice sempre «in casa»), errore in giorni sulla fine
  prevista e quota delle fini entro ±3 giorni;
- **verdetto**: quante offerte hanno un prezzo di riferimento, precision e recall di «conviene»
  (vero = almeno 10% sotto il prezzo vero nell'abituale), 20 verdetti da guardare a mano;
- **carrello**: risparmio vero della lista (ai prezzi veri) contro quello dichiarato, famiglie
  con un secondo negozio, proposte che costano più dell'abituale.

Con `--semi N` (in `make eval` `SEMI=20`) gira i semi da `--seme` a `--seme + N - 1`: ognuno in
`semi/seme-<k>/`, il primo anche al solito posto, e il report aggiunge «Simulatore su più semi»
con media ± deviazione standard di ogni metrica (pochi secondi a seme, costo zero).

```sh
uv run spesometro-eval simulatore     # --famiglie 2 per una prova veloce, --oggi AAAA-MM-GG
uv run spesometro-eval simulatore --semi 20 --oggi 2026-12-08
docker rm -f -v spesometro-eval-pg
```
