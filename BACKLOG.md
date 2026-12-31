# Backlog

Fonte di verità versionata. I ticket di dettaglio stanno in `.scratch/s1/issues/` e `.scratch/s2/issues/` (non in git).

## S1

Allineato alla SPEC v1.4 (9/11). Ordine di dipendenza: 01 → 02, 03, 05, 06 → 07 → 08 → 09.

| #  | Titolo                                                      | Stima | Stato           | Bloccato da    |
|----|-------------------------------------------------------------|-------|-----------------|----------------|
| 01 | Scaffold monorepo e deploy "hello" su Railway EU            | 4 h   | fatto (19/11)   | —              |
| 02 | Schema dati v1.4 (gruppi, `Flyer`, provenienza), Alembic    | 3,5 h | fatto (19/11)   | 01             |
| 03 | Login lato server con Supabase Auth in NiceGUI              | 1,5 h | fatto (25/11)   | 01             |
| 05 | Minimizzazione: ridimensionamento e redazione del JSON      | 1 h   | fatto (26/11)   | 01             |
| 06 | Schemi di estrazione, formato del golden set e scorer       | 1,5 h | fatto (25/11)   | 01             |
| 07 | Annotazione del golden set S1                               | 3 h   | fatto (1/12)    | 06             |
| 08 | Estrazione scontrini con Provider e guardrail somma/totale  | 3 h   | fatto (1/12)    | 05, 06, 07     |
| 09 | Estrazione volantini e gate di precision S1                 | 3 h   | fatto (2/12)    | 06, 07, 08     |

Totale stimato: 20,5 h (17,5 h di agente + 3 h umane; prerequisiti umani esclusi).

## S2

Quattro ticket; il resto della SPEC v1.4 §9 è diventato le feature di S3 e S4. Gate della fetta verticale online entro il 7/12 (SPEC appendice D): superato il 3/12, con 10, 11 e 12 verificati sul deploy.

| #  | Titolo                                                      | Stima | Stato           | Bloccato da    |
|----|-------------------------------------------------------------|-------|-----------------|----------------|
| 10 | Salvataggio scontrino: upload → `Job` → DB con deduplica    | 3 h   | fatto (3/12): PR #8 unita, verificato sul deploy | 02, 03, 08     |
| 11 | Matching a catalogo vuoto e coda di revisione               | 43 h  | fatto (3/12): PR #9 unita, verificato sul deploy; golden set verificato (5/12); calibrazione delle soglie fatta (ticket 21, PR #17: restano 0,85 e 0,40) | 10             |
| 12 | Magazzino ai livelli 0–1, lista per catena, pagine minime   | 15,5 h | fatto (3/12): PR #11 unita, verificato sul deploy | 11             |
| 04 | Backup settimanale ridotto su Cloudflare R2                 | 1 h   | fatto (1/12)    | 02             |

Promemoria umani legati al 04: test di ripristino fatto il 1/12 (`docs/ripristino.md`); run manuale del backup il 18/12, dopo l'ultimo deploy (ADR 0011, precisazione del 5/12).

## S3

Prima feature: salvataggio di volantini e offerte (spec `.scratch/salvataggio-volantini/spec.md`, ticket in `.scratch/salvataggio-volantini/issues/`, ADR 0023).

| #  | Titolo                                                      | Stima | Stato           | Bloccato da    |
|----|-------------------------------------------------------------|-------|-----------------|----------------|
| S3-1 | Salvataggio volantini: caricamento → testata → pagine → `Offer` → gruppi, `/offerte` | 25,5 h | fatto: ticket 01–12 (PR #12), ticket 13 verificato sul deploy (salvataggio, eliminazione, «Riabbina le offerte»); `/offerte` provata con un volantino valido nella verifica di S3-2 (Lidl 3–9/12, 5/12); «non è questo» in uso sulla demo, con «Annulla» dalle rifiniture del 9/12 (PR #32) | S2-11, S2-12 |
| S3-2 | Verdetto sulle offerte: prezzo di riferimento, confronto a confezione per i gruppi al pezzo, «offerte che ti riguardano» in home | 8 h | fatto (5/12): ticket 01–05 e revisione del diff, PR #14 unita; ticket 06 verificato sul deploy col volantino Lidl 3–9/12 (6 offerte abbinate, tutte «storico insufficiente»: ogni gruppo ha un solo acquisto) | S3-1 |
| S3-3 | Lista ottimizzata: prezzo in catena, soglia di viaggio, scorta extra, grafo LangGraph con approvazione, `/preferenze` | 18 h | fatto (5/12): ticket 01–07 (PR #19 unita), 08 verificato sul deploy (0006 applicata, proposta e approvazione in produzione) | S3-2 |
| S3-4 | Account demo: scenario sintetico di 4 mesi, comando `spesometro_db.demo` con guardia `DEMO_USER_ID`, fascia «storico sintetico» | 4 h | fatto (7/12): ticket 01–04 nella PR #22 unita, ADR 0028; 05 fatto: utente demo, `DEMO_USER_ID` e seed in produzione; reseed con `railway run` e guardia sull'utente sbagliato (9/12, `docs/demo.md`) | S3-3 |
| S3-5 | Magazzino completo: feedback, livello 2, scadenza a mano, ricalcolo notturno con «Ricalcola ora»; offerte che seguono il gruppo del prodotto | 7 h | fatto (7/12): ticket 01–08 nella PR #22 unita, ADR 0029, migrazione 0007 in produzione | S3-3 |

## S4

Guardrail e pagina privacy (spec `.scratch/guardrail-s4/spec.md`, ticket in `.scratch/guardrail-s4/issues/`, ADR 0030).

| #  | Titolo                                                      | Stima | Stato           | Bloccato da    |
|----|-------------------------------------------------------------|-------|-----------------|----------------|
| S4-1 | Guardrail: tetto di spesa, quota demo, caricamenti all'ora, /health, /privacy | 6 h | fatto (8/12): ticket 01–05, PR #23 unita con la #24; 06: `/health` e `/privacy` verificati sul deploy, UptimeRobot su `/health` e LangSmith EU attivi (Youness, 8/12) | S3-4 |

Chat minimale sui dati (spec `.scratch/chat-minimale/spec.md`, ticket in `.scratch/chat-minimale/issues/`, ADR 0031).

| #  | Titolo                                                      | Stima | Stato           | Bloccato da    |
|----|-------------------------------------------------------------|-------|-----------------|----------------|
| S4-2 | Chat minimale: `/chat` con cinque tool in sola lettura (il quinto, `confronta_prezzi`, dall'8/12), «Fonti», ricerca nei volantini con `mistral-embed` su pgvector, golden set v3 di 23 domande | 10 h | fatto (8/12): ticket 01–08, PR #24 unita, 0008 in produzione; 09 verificato sul deploy sulla demo (magazzino, ricerca nei volantini, offerta non abbinata trovata); in produzione con Claude Haiku 5.5 dall'8/12 (`CHAT_PROVIDER=anthropic`, ADR 0031) | S4-1 |

Interfaccia «Scaffale» (spec `.scratch/design-ui/spec.md`, ticket in `.scratch/design-ui/issues/`, ADR 0032, `DESIGN.md`).

| #  | Titolo                                                      | Stima | Stato           | Bloccato da    |
|----|-------------------------------------------------------------|-------|-----------------|----------------|
| S4-3 | DESIGN.md e UI: tema, cornice, home a cartellini, offerte e magazzino a registro, lista a scontrini, chat | 22 h | fatto (8/12): ticket 01–11, PR #26 unita e verificata sulla demo in produzione; pagina di accesso ridisegnata nella PR successiva; detector Impeccable a 0 | S4-2 |
| S4-4 | Prova su proiettore (Youness): a 3 metri si leggono prezzo, verdetto e catena in home, offerte e lista | 0,5 h | fatto (8/12): tutto leggibile | S4-3 |
| S4-5 | Eval finale: chat Mistral e Haiku ×3, simulatore di famiglie (magazzino, verdetto, carrello), matching nel tempo, `make eval` e report finale unico | 14 h | fatto (8/12): PR #29, `eval/reports/report-finale-2026-12-08.md`, 0,13 USD; report del 9/12 con metriche separate, intervalli e chat v3 (`report-finale-2026-12-09.md`, 0,17 USD, PR #34) | S4-2 |

Rifiniture prima del freeze (spec `.scratch/rifiniture-freeze/spec.md`, ticket in `.scratch/rifiniture-freeze/issues/`).

| #  | Titolo                                                      | Stima | Stato           | Bloccato da    |
|----|-------------------------------------------------------------|-------|-----------------|----------------|
| S4-6 | Sottodominio `spesometro.younesslijassi.com` dichiarato in `.railway/railway.ts` | 0,5 h | fatto (9/12): PR #31 unita, ADR 0034; «Wait for CI» dichiarato nella PR #33, unita il 9/12 con la #34 | — |
| S4-7 | Rifiniture 01–10: `/privacy` senza ritaglio, quota demo sui soli caricamenti, blocco degli accessi per indirizzo ed email, `Job` orfani e priorità in coda, riga «modello · tempo · costo», `/come-funziona` col grafo, home a matching finito, lista approvata con «Perché così», testi e «Annulla», demo con revisione | 22 h | fatto (9/12): PR #32 unita con la #31 in un solo deploy; precisazioni ad ADR 0007, 0029, 0030 | S4-5 |
| S4-8 | Rifiniture 10–13: reseed con `railway run` e guardia, privacy con la chat Anthropic, ritocchi della lista, eval con metriche oneste (ADR 0035) | 4,5 h | fatto (9/12): PR #34 unita con la #33 in un solo deploy | S4-7 |
| S4-9 | Documenti coerenti e README finale in 8 sezioni | 3 h | fatto (9/12), nella PR #34 | S4-8 |
| S4-10 | Repo presentabile per la commissione: indice degli ADR, guida alla lettura e screenshot nel README, quale report leggere, una feature d'esempio pubblicata (`docs/esempio-feature/`), residui dei documenti | 3,5 h | fatto (15/12): sola documentazione, PR #37, nel deploy raggruppato del 17/12 insieme ai costi reali (PR #35) | S4-9 |
| S4-11 | Repo da curriculum: via «progetto d'esame» da README, PRODUCT, glossario, pagina di accesso e `/privacy`; resta una riga sul master; credenziali demo su richiesta all'autore | 0,5 h | fatto (15/12): nel deploy raggruppato del 17/12 | S4-10 |

## Dopo l'esame

| #  | Titolo                                                      | Stima | Stato           | Bloccato da    |
|----|-------------------------------------------------------------|-------|-----------------|----------------|
| S5-1 | Etichetta «abbinamento automatico» sulle offerte (ADR 0024, precisazione 25/12); `docs/demo.md`, README e DESIGN allineati alla demo senza fascia | 1 h | fatto (25/12): PR #48, unita con la #47 in un solo deploy | — |
| S5-2 | NiceGUI 4.2.0 e librerie senza `orjson` (ADR 0037) | — | fatto (22/12): PR #47, unita con la #48 | — |
| S5-3 | Connettore MCP privato, plugin e catalogo comune spento (ADR 0038, 0039; migrazione 0009) | — | fatto (25/12): PR #49, connettore acceso con `MCP_INDIRIZZO` | — |
| S5-4 | Sentinella: `sentinella.yml` e `spesometro_db.sentinella` avviano Claude sui guasti (ADR 0040) | 2 h | fatto (25/12): PR #51 | — |
| S5-6 | Matching degli scontrini lunghi: blocchi da 8 righe, 4 insieme, timeout di 120 s, righe perse richieste una volta (ADR 0027, precisazione 25/12); scarto della chat in percento | 1,5 h | fatto (26/12): PR #50 | — |
| S5-7 | La home dice quando l'abbinamento automatico di uno scontrino non è riuscito | 0,5 h | fatto (26/12): PR #52 | — |
| S5-8 | Volantini: con due pesi stampati la confezione è quella del prezzo al kg (`volantino-v3`, ADR 0041) | 1 h | fatto (26/12): PR #53, unita con la #52 | — |
| S5-9 | La sessione regge ai deploy: tabella `sessione_accesso`, cookie a 30 giorni (ADR 0042; migrazione 0010) | 2 h | fatto (29/12): PR #54, unita con la #55 | — |
| S5-10 | Indice dei prezzi personale: pagina `/prezzi`, stesso prodotto nella stessa catena, 8 settimane contro 8 (ADR 0043; nessuna migrazione) | 3 h | fatto (29/12): PR #55, unita con la #54 | — |
| S5-11 | Grafico generale su `/prezzi`: una barra con le voci aumentate, uguali e calate, anche senza percentuale | 1 h | fatto (29/12): PR #57 | — |
| S5-12 | Tetti e quote alla conferma: 1 $ per utente (coda compresa), allarme a 5 $ che ferma anche il worker, quote al giorno, limiti della chat per tutti, costo dei tentativi (ADR 0030, precisazione del 29/12; nessuna migrazione) | 16–18 h | fatto (29/12): PR #58 | — |
| S5-13 | Caricamenti e coda con più utenti: 40 MB e sessione controllati dal server, immagini grandi decodificate già ridotte, secondo tentativo di salvataggio, fine pagina e abbinamento insieme, recupero orario (ADR 0044; nessuna migrazione) | 11,5 h | fatto (29/12): PR #58 | — |
| S5-14 | Riassunto in inglese in cima al README; le 14 coppie dell'F1 prodotto scritte nella sezione 5 (revisione del 29/12) | 0,5 h | fatto (29/12): PR #60 | — |
| S5-15 | Test di integrazione in CI: job `integration` con il Postgres usa e getta di `conftest.py` | 0,5 h | fatto (29/12): PR #60 | — |
| S5-16 | Conto bloccabile e sessione ricontrollata: stato del conto, chiusura delle schede sul server, collegamenti MCP di 180 giorni al più, tentativi di login contati prima della verifica (migrazione 0011) | 12,5 h | in corso (29/12): PR #61, ticket 01, 02, 04, 05 fatti; indirizzo del client da `X-Real-IP` in una PR a parte; 03 e 06 da fare | — |
| S5-18 | App pronta per Render gratuito: indirizzo da `INTESTAZIONE_INDIRIZZO`, `/vivo`, memoria, coda ogni 5 s, `render.yaml` (ADR 0047) | 4 h | fatto (31/12): PR #66, ticket 01-04; prova e passaggio nella S6-6 | S5-13 |

## Facoltativi

Fuori calendario: si fanno solo se avanza tempo, senza deploy (SPEC §3.2, colonne extra dell'eval).

- **Colonna LlamaExtract nell'eval** (valutato il 25/11). Servizio ospitato di LlamaIndex: accetta gli schemi del ticket 06 come JSON Schema e restituisce confidenza e citazione per campo. Piano gratuito: 10.000 crediti al mese, circa 400 pagine con estrazione in modalità Agentic. Solo eval, mai produzione: il modello dietro al servizio non è dichiarato né pinnabile (ADR 0002, ADR 0012). Secondo uso: terza prova sul gate dei volantini (ticket 09) se la precision resta sotto il 70% anche con OCR 4.1, prima dell'inserimento assistito. Condizioni: regione UE (`api.cloud.eu.llamaindex.ai`), cache spenta, client su `httpx` e non `httpx2`. Da verificare prima: supporto WEBP (i volantini raccolti sono in WEBP), limiti e prezzi sul sito.

## S6

Piano 2027: dieci famiglie che usano l'app da sole entro il 31/3/2027, in tutta Italia. Spec e ticket in `.scratch/<slug>/` (copia in `/mnt/project-files/piano-2027/<slug>/`); ordine delle PR e migrazioni in `piano-2027/ordine.md`; rilievi della revisione incrociata in `piano-2027/revisione-incrociata.md`. Prerequisito del primo invito: il blocco A della revisione completa del 29/12.

| #  | Titolo                                                      | Stima | Stato           | Bloccato da    |
|----|-------------------------------------------------------------|-------|-----------------|----------------|
| S6-1 | Offerte già pronte: offerte del catalogo condivise (ticket 00, cinque fette), catalogo comune acceso, categoria delle offerte, `/offerte` senza scontrini, «Le tue cose», allarme sui volantini (`offerte-pronte`) | 51 h | spec e ticket pronti (29/12); il ticket 00 aspetta il sì di Youness | revisione, punti 1-3 e 8 |
| S6-2 | Scontrino in due tocchi: icona sulla Home, fotocamera diretta, foto ridotta nel telefono, «I tuoi scontrini», conferma in un tocco (`scontrino-due-tocchi`) | 18,5 h | fatto (29/12): PR #63, ticket 01-08 e 12, circa 1 h reale di agente; restano a Youness le prove su telefoni veri (09) e sugli scontrini lunghi (10) | nessuno |
| S6-3 | Entrare da soli: posta, inviti, conto e recupero password, benvenuto, misure d'uso, eliminazione, `/privacy`; migrazione unica dei conti (`entrare-da-soli`) | 34,5 h | spec e ticket pronti (29/12) | revisione, punti 1-3, 6, 7 |
| S6-4 | Promemoria della settimana: una email il venerdì alle 18, senza modello, con disiscrizione (`promemoria-settimana`) | 14,5 h | spec e ticket pronti (29/12) | S6-3; S6-1/00a |
| S6-5 | Tutta Italia: edizioni dei volantini per catena, volantini caricati solo da noi, Lidl scaricato da solo, copertura dichiarata, pagina «Chiedi un invito» (`tutta-italia`) | 39 h | spec e ticket pronti (29/12); ticket 10 sospeso | S6-1, S6-3; via di Youness sull'ADR 0039 |
| S6-6 | Hosting da Railway a Render gratuito: passaggio in una sera, `/privacy`, README, SPEC (ADR 0048) | 3 h | in corso (31/12): PR #NN in bozza, al posto della #65; si unisce solo la sera del passaggio | conto Render e variabili di Youness |

## Seguiti

- **Scontrino in due tocchi, da provare a mano** (S6-2, 29/12). Fotocamera, icona e doppio login su un iPhone e un Android veri (ticket 09); cinque scontrini di carta da 40-60 righe con una foto sola (ticket 10): se più di uno non torna si apre il ticket 11, più foto per scontrino.
- **PDF pesanti: rasterizzazione in un processo separato, da fare prima di riaprire il caricamento dei volantini agli utenti** (revisione di S5-13, 29/12). Oggi gira in un thread dell'app, che non si può fermare e non ha un tempo massimo; un processo a parte si può chiudere, e per un volantino normale il suo avvio non si nota.
- **Golden set senza scontrini lunghi** (S5-6, 25/12). Il più lungo ha 14 righe; per ora si provano unendone alcuni (`matching --unisci 26`).
- **«Abbinamento automatico» su quasi ogni offerta** (revisione di S5-1, 25/12). Il matching scrive sempre `auto`, anche quando l'offerta arriva da un alias già rivisto: sui volantini veri l'etichetta compare su ogni offerta abbinata e distingue poco. Cura possibile: non mostrarla se l'abbinamento viene da un alias rivisto. Cambia una regola di ADR 0024: da decidere.
- **Codice della fascia demo non più usato** (S5-1, 25/12). `fascia_demo`, `TESTO_FASCIA`, `testo_lavori` e lo stile `sc-fascia-demo` non hanno più chiamanti dal 18/12 (ADR 0028). Da togliere con i loro test, oppure da riusare per mostrare la quota.
- **Schema JSON degli importi mandato al provider** (revisione del ticket 06, 2/12). `model_json_schema(mode="validation")` in `volantino.py` (e probabilmente lo stesso negli scontrini) genera `anyOf [number, string]` per gli importi `Decimal`: il provider vede due tipi e può rispondere con una stringa come «4,90 €/kg». Oggi lo compensa il prompt (`prezzo_unitario`: solo il numero, con il punto). Correggerlo cambia la richiesta: serve una nuova versione del prompt, nuove cassette e nuove corse dell'eval.
- ~~**Ogni deploy fa uscire tutti gli utenti**~~ (verifica di S2-10 sul deploy, 3/12). Chiuso da S5-9: sessioni aperte su Postgres (ADR 0042).
- **Doppio caricamento concorrente dello stesso file** (revisione di S2-10, 2/12). `cerca_doppione` e `carica_scontrino` non sono atomici: due schede o un doppio invio nello stesso istante creano due bozze e due originali. Con due utenti è raro e senza danni (la seconda conferma è bloccata dalla chiave naturale). Cura: `pg_advisory_xact_lock` su utente e impronta attorno a controllo e accodamento.
- ~~**Esecuzione tardiva con due processi**~~ (revisione di S2-10, 2/12). `completa`/`fallisci` scrivono solo se il `Job` è `running`, ma non distinguono due esecuzioni entrambe `running` (lease scaduto durante un deploy sovrapposto): servirebbe confrontare anche `tentativi`. Con 1 replica e 1 worker non succede. Chiuso dalla code review delle rifiniture (9/12): le scritture d'esito ricevono il `JobPreso` e scrivono solo con gli stessi `tentativi`; succedeva davvero col ri-accodamento all'avvio durante un deploy.
- **Due worker sullo stesso testo** (revisione di S2-11, 3/12). Due `Job` di matching in parallelo sullo stesso testo grezzo creano due prodotti: `ON CONFLICT DO NOTHING` sull'alias fa vincere il primo e lascia il secondo prodotto senza alias. Con 1 worker non succede; il prodotto orfano resta fuori da revisione e candidati. Da chiudere se si passa a più worker.
- **Costo dei tentativi falliti del matching** (revisione di S2-11, 3/12). Un `Job` che fallisce dopo la risposta del modello ripaga la chiamata al tentativo successivo, e il costo del tentativo perso non resta scritto. Lo stesso vale se la chiamata supera il lease di 5 minuti (429 di Mistral con backoff): la riesecuzione è sicura ma paga due volte.
- **Ordine delle righe dello scontrino** (S2-11, 3/12). `receipt_line` non ha una colonna d'ordine: al modello le righe vanno ordinate per testo grezzo, non come sullo scontrino. Serve una colonna di posizione se il contesto delle righe vicine aiuta il matching o se la UI deve mostrare lo scontrino com'è.
- **«Riprova» e «Rifiuta» in revisione** (S2-11, 3/12). Un errore del database durante il clic su «Riprova» in home non mostra alcun messaggio; «Rifiuta» non chiede conferma.
- **Da verificare sui servizi reali** (S2-10 e S2-11, 3/12). `DELETE` su Supabase Storage di un oggetto assente e autenticazione col solo `apikey`; `extensions.similarity` su Supabase. Provati solo con finti e col Postgres dei test.
- **Zona grigia ripagata a ogni riprova delle offerte** (revisione di S3-1, 3/12). `matching_offerte_valide` rimanda al modello di testo le stesse offerte in zona grigia a ogni `Job`, senza memoria dei «nessuno» già decisi: il costo cresce con ogni revisione che crea o cambia un gruppo. Cura possibile: richiamare il modello solo per le offerte i cui candidati sono cambiati.
- **`matching_volantino` lungo** (S3-1, 3/12). Una query a trigrammi per offerta e le offerte in zona grigia al modello a blocchi da 20, quattro alla volta (S5-6; prima in sequenza): con 60 pagine e i 429 di Mistral può superare il lease di 5 minuti (la riesecuzione è sicura, ma ripaga il modello). Misurare sul deploy; se serve, lease più lungo per quel tipo.
- **Prop `batch` dell'upload dei volantini** (S3-1, 3/12). I test consegnano i file con `handle_uploads`: che Quasar mandi tutte le immagini scelte in una richiesta sola va verificato nel browser sul deploy (ticket 13).
- **Doppio caricamento concorrente dello stesso volantino** (S3-1, 3/12). Come per gli scontrini: `cerca_doppione` e l'accodamento non sono atomici; due preparazioni dello stesso file possono nascere insieme; alla conferma vince la prima (`GiaSalvato`, o il vincolo unico su utente e `sha256` se le conferme sono simultanee: errore senza messaggio).
- **Home ferma su «Abbinamento in corso»** (verifica di S2-11 sul deploy, 3/12). Dopo «Riprova» in home il testo resta «Abbinamento in corso» anche a `Job` finito, finché non si ricarica la pagina.
- **Pagine fallite e quota demo** (S4-1, 7/12). «Riprova le pagine fallite» passa dai guardrail chiedendo un lavoro per pagina, ma rimette in coda i `Job` esistenti invece di crearne: la quota demo, che conta i `Job` creati nel giorno, non le conta dopo. I tetti di spesa sì. Cura, se serve: contare anche i `Job` rimessi in coda nel giorno.
- ~~**`HEAD /health` risponde 404**~~ (verifica di S2-11 sul deploy, 3/12). Chiuso da S4-1 (7/12): `/health` risponde a `GET` e `HEAD` e prova il database.
- **Resi nel magazzino** (revisione di S2-12, 3/12). Una riga di reso (prezzo negativo) non conta come acquisto, ma non riduce la quantità dell'acquisto originale: il latte comprato e reso resta in magazzino.
- **Mezzo decimale col tasso salvato** (revisione di S2-12, 3/12). Il tasso in `inventory_item` ha 4 decimali: una quantità in lista esattamente a metà del decimale (0,75 L) può mostrarsi 0,7 invece di 0,8. Lo scarto resta sotto mezzo decimale.
- **Scorta extra in un'altra catena** (verifica della demo sul deploy, 6/12). Se l'offerta forte è in una catena diversa da quella della riga del gruppo, `aggiungi_scorta_extra` apre una seconda riga dello stesso gruppo (acqua da Lidl e da Eurospin). Nella demo evitato dallo scenario; con dati reali può capitare. Cura possibile: spostare tutta la riga nella catena dell'offerta se conviene, oppure scorta extra solo nella catena della riga.
- **Database giù sui pulsanti dei volantini** (revisione di S4-1, 7/12). «Conferma», «Riprova le pagine fallite» e «Riabbina le offerte» non mostrano un messaggio se il database non risponde (già prima di S4-1; ora il controllo dei guardrail fa una query in più). «Riprova le pagine fallite» chiede alla quota tante pagine quante ne mostrava la pagina, che può essere vecchia di qualche secondo.
- **Riuso della lettura per pagina** (opzione D dell'esame del 18/12, ADR 0036). Il riuso alla conferma vale solo per il file identico al byte: un PDF riscaricato con metadati diversi, o le stesse immagini in un altro ordine, si rileggono da capo. Cura: cache dell'estrazione per hash della pagina rasterizzata, con una tabella nuova (RLS, JSON grezzo, versione del prompt); oggi i `Job` di pagina non conservano l'hash della pagina. Dopo l'esame.
- **Catalogo dei volantini condiviso tra account** (opzione C dell'esame del 18/12, ADR 0036). `Flyer` e `Offer` globali con una tabella ponte per l'abbinamento dell'utente: niente copie, ma 2–3 giorni di lavoro, migrazione con spostamento dei dati veri e riapertura di ADR 0014 punto 8. Scartata prima dell'esame.
- **Versione del prompt nel riuso della lettura** (ADR 0036, 18/12). La copia eredita l'estrazione del donatore anche se nel frattempo il prompt delle pagine è cambiato (`versione_prompt` sta nel `risultato` dei `Job` di pagina, che la copia non ha). Oggi il prompt è congelato; se cambia, il donatore va filtrato per versione o la lettura rifatta.
