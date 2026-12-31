# Spesometro

[![CI](https://github.com/CodeYouness/spesometro/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/CodeYouness/spesometro/actions/workflows/ci.yml)

> **English summary.** The rest of this README, the code and the commit history are in Italian.
>
> Spesometro is a grocery assistant for one household. It reads photos of receipts and supermarket flyers (Lidl, Eurospin, Coop), builds a history of the prices the household really pays, estimates what is running out at home and proposes a shopping list split by store. The list has no effect until the user approves it. It runs at [spesometro.younesslijassi.com](https://spesometro.younesslijassi.com); registration is closed and a demo account with synthetic data is available on request.
>
> - **The model reads, the code decides.** A vision model extracts receipts and flyer pages as schema-validated JSON, and a text model matches receipt lines to products. Reference prices, stock levels, the "good deal" verdict and the choice of store are pure, tested functions in [`packages/core`](packages/core/src/spesometro_core/), with no model call.
> - **Human approval.** The list is a fixed [LangGraph workflow](apps/web/src/spesometro_web/lista/grafo.py) that stops at an `interrupt()`, checkpoints to Postgres and survives a deploy. It is a workflow with approval, not an autonomous agent.
> - **One process, one database.** NiceGUI mounted on FastAPI, an asyncio worker and a job queue in Postgres (`FOR UPDATE SKIP LOCKED`, leases, retries, cost recorded per job), `pg_trgm` for fuzzy matching, pgvector for search in the flyers, Alembic migrations, Docker image deployed on Render (EU).
> - **Evaluation that states its limits.** Product matching was measured with repeated runs, because a single run looked like 85% F1 while six runs gave 72% ± 14. Raising the model's reasoning effort gave 86% ± 3.5 at about twice the cost, and the configuration was chosen for its stability. The golden set is small: 10 receipts of one household, 78 lines, and the F1 is pairwise over 14 same-product pairs, so a single pair moves it by three to six points. Stock, verdict and basket are measured on simulated households. Details in [section 5](#5-valutazione) and in the [final report](eval/reports/report-finale-2026-12-09.md).
> - **Tests.** About 2,200 unit tests run offline on recorded cassettes, and about 840 integration tests run against a throwaway Postgres; both run in [CI](.github/workflows/ci.yml).
> - **How it was written.** Final project of Boolean's AI Engineering master (December 2026), written with an AI coding assistant (Claude Code) from a written spec, with one short decision record per choice ([docs/adr/](docs/adr/README.md)). The method is in [docs/ai-workflow.md](docs/ai-workflow.md).

> **Guida rapida.** L'app è su [spesometro.younesslijassi.com](https://spesometro.younesslijassi.com) e si entra con un account demo, su richiesta all'autore. Per farsi un'idea in dieci minuti:
>
> 1. il [percorso di 5 minuti](#percorso-di-5-minuti) sull'app, che finisce sulla pagina `/come-funziona`;
> 2. le [scelte AI](#4-scelte-ai) e la [valutazione](#5-valutazione), con il [report finale](eval/reports/report-finale-2026-12-09.md);
> 3. il codice che decide: le regole pure in [`packages/core`](packages/core/src/spesometro_core/) (per esempio [`lista.py`](packages/core/src/spesometro_core/lista.py)), il [`Provider`](packages/core/src/spesometro_core/provider/) dei modelli, il [grafo con approvazione](apps/web/src/spesometro_web/lista/grafo.py);
> 4. le decisioni, una per file, dall'[indice degli ADR](docs/adr/README.md);
> 5. il metodo di lavoro con l'assistente AI: [docs/ai-workflow.md](docs/ai-workflow.md) e [una feature d'esempio](docs/esempio-feature/lista-ottimizzata/) con grill, spec e ticket.

**Indice:** [1. Cos'è](#1-cosè) · [2. Demo](#2-demo) · [3. Architettura](#3-architettura) · [4. Scelte AI](#4-scelte-ai) · [5. Valutazione](#5-valutazione) · [6. Guardrail e privacy](#6-guardrail-e-privacy) · [7. Costi, deploy, backup](#7-costi-deploy-backup) · [8. Limiti, lavoro futuro, avvio in locale](#8-limiti-lavoro-futuro-avvio-in-locale)

## 1. Cos'è

Spesometro è un assistente per la spesa alimentare di una famiglia. Da **foto di scontrini** e da **volantini** (Lidl, Eurospin, Coop) costruisce lo storico di prezzi e acquisti, stima cosa sta per finire in casa e propone una **lista della spesa divisa per catena**, che l'utente approva prima dell'uso. Risponde a tre domande: questa offerta conviene davvero rispetto a quanto la pago io? Cosa mi manca? In quale negozio conviene andare questa settimana?

> **L'LLM serve per il linguaggio (estrarre, matchare, spiegare); il codice deterministico prende le decisioni.** Dove i dati non bastano l'app lo dice («storico insufficiente», «stima provvisoria», «≈»), e lista e chat mostrano da dove vengono i prezzi.

Il nome è lo stesso di un vecchio adempimento fiscale italiano, con cui il progetto non ha nulla a che fare: qui "spesometro" misura la spesa di casa.

Nasce come progetto finale del Master in AI Engineering di Boolean (dicembre 2026). Il perimetro, le regole e le scelte sono in [SPEC.md](SPEC.md); le decisioni prese strada facendo, una per file, in [docs/adr/](docs/adr/README.md); l'avanzamento ticket per ticket in [BACKLOG.md](BACKLOG.md). A chi serve e come parla l'app: [PRODUCT.md](PRODUCT.md).

## 2. Demo

L'app è su **https://spesometro.younesslijassi.com**. Si entra solo con un account: la registrazione è chiusa. Le credenziali dell'account demo non stanno in questo README né altrove nel repo (ADR [0011](docs/adr/0011-operativita-ridotta.md)): il repo è pubblico e chiunque potrebbe esaurire la quota giornaliera della demo. Si chiedono all'autore.

L'account demo contiene uno **storico sintetico** generato da script: una coppia, 35 gruppi di prodotti, 4 mesi di scontrini (Lidl ogni settimana, Eurospin e Coop una volta al mese) e tre volantini della settimana con offerte scelte per mostrare ogni caso. Dal 18/12 può contenere anche volantini veri, che sono pubblici, caricati a mano. Lo storico si rigenera con un comando ([ADR 0028](docs/adr/0028-account-demo-sintetico.md), [docs/demo.md](docs/demo.md)).

| Home: le offerte che ti riguardano | Lista proposta, da approvare |
|---|---|
| ![Home con i cartellini delle offerte e il verdetto rispetto al prezzo pagato di solito](docs/img/home.png) | ![Proposta di lista divisa tra Lidl ed Eurospin, tratteggiata finché non è approvata](docs/img/lista.png) |

Le immagini vengono dal server di sviluppo con lo storico sintetico (`scripts/dev_ui.py`), non da dati reali.

### Percorso di 5 minuti

1. **Home.** Le «offerte che ti riguardano», cioè le offerte sui prodotti che la famiglia compra, con il verdetto rispetto al prezzo pagato di solito («−18% rispetto a quanto lo paghi»), e la colonna «Da fare».
2. **Caricamento di uno scontrino.** Una foto sintetica: il telefono la rimpicciolisce prima di mandarla, il server toglie i metadati e la passa al modello vision; il JSON estratto passa dalla redazione (codice fiscale, carte, codici fedeltà) e dal controllo «somma delle righe = totale». La bozza mostra la riga «modello · tempo · costo» del lavoro. Se la somma torna si conferma con un tocco; alla conferma l'originale viene eliminato e un riepilogo dice quali di quei prodotti sono in offerta. `/scontrini` li elenca tutti.
3. **Matching e revisione.** Le righe vengono abbinate ai prodotti del catalogo e ai gruppi (il «bisogno», per esempio «latte UHT»). In `/revisione` restano gli abbinamenti a confidenza media: la persona conferma, corregge o rifiuta, e ogni conferma diventa un alias per la prossima volta.
4. **Magazzino.** Ogni gruppo ha un livello (0, 1, 2) e una confidenza: «stima provvisoria» con pochi acquisti, quantità con «≈» al livello 1. «È finito» corregge il tasso di consumo (come «ne ho ancora» nella lista); «Ricalcola ora» fa subito il calcolo che di solito gira di notte.
5. **Offerte.** `/offerte` mostra il registro per catena, con «conviene», «nella norma», «non conviene», «serve la carta» e «storico insufficiente» dove i dati non bastano.
6. **Lista con approvazione.** In `/lista`, «Prepara la lista» avvia il workflow: la proposta divide la spesa tra Lidl ed Eurospin perché il risparmio supera la soglia di viaggio di 5 €, e scarta Coop perché sotto soglia. La persona approva, modifica o scarta; la lista approvata mostra prezzi, fonti e «Perché così».
7. **I tuoi prezzi.** `/prezzi` dice di quanto sono cambiati i prezzi di ciò che la persona compra: stesso prodotto nella stessa catena, 8 settimane contro 8. Con pochi dati niente percentuale, solo i confronti possibili ([ADR 0043](docs/adr/0043-indice-dei-prezzi-personale.md)).
8. **Chat.** In `/chat` una domanda come «A quanto è il latte in offerta da Eurospin questa settimana?» trova l'offerta e cita le fonti sotto la risposta.
9. **Come funziona.** `/come-funziona` mostra il grafo LangGraph vero (generato dal codice), la pipeline, i modelli in uso e i guardrail.

## 3. Architettura

```mermaid
flowchart LR
    U[Browser] -->|NiceGUI, login lato server| A
    subgraph R[Render EU: 1 servizio, 1 replica, 1 worker uvicorn]
        A[FastAPI + NiceGUI<br/>pagine e /health]
        W[Worker asyncio<br/>coda Job in Postgres]
        N[Ricalcolo notturno<br/>magazzino e prezzi]
        G[Grafo LangGraph<br/>lista con approvazione]
    end
    A -->|accoda Job| DB
    W -->|estrazione, matching, embedding| P[Provider: Anthropic / Mistral]
    W --> DB
    N --> DB
    G -->|checkpoint| DB
    A -->|chat: tool in sola lettura| P
    DB[(Supabase EU<br/>Postgres + pgvector + pg_trgm<br/>Auth, Storage)]
    W -.->|tracce con input e output nascosti| L[LangSmith EU]
    GH[GitHub Actions] -->|backup settimanale cifrato| R2[(Cloudflare R2)]
```

Un solo processo Python fa tutto: pagine web, API, worker della coda e ricalcolo notturno, avviati nel `lifespan` di FastAPI. La coda dei lavori è una tabella `job` in Postgres (`FOR UPDATE SKIP LOCKED`, lease con scadenza, priorità per tipo, ripresa dei lavori orfani all'avvio). Gira **una replica con un worker uvicorn**: NiceGUI 4 non accetta più worker e Render non ha sessioni sticky ([ADR 0003](docs/adr/0003-nicegui-4.md)). Tutte le connessioni al database passano dal session pooler di Supabase sulla porta 5432 ([ADR 0001](docs/adr/0001-pooler-5432.md)).

Le regole del dominio (magazzino a livelli, prezzo di riferimento, verdetto, quantità in lista, soglia di viaggio, guardrail) sono funzioni pure in `packages/core`, senza dipendenze da web né database, e sono testate a parte.

```text
apps/api        processo unico: FastAPI, NiceGUI montato, worker e ricalcolo nel lifespan, /health
apps/web        pagine NiceGUI, login, grafo della lista, chat, guardrail agli ingressi
packages/core   dominio, regole, schemi di estrazione, Provider dei modelli, minimizzazione
packages/db     modelli SQLAlchemy async, migrazioni Alembic, coda, tool della chat, seed demo
eval            golden set (solo annotazioni), scorer, simulatore di famiglie, report
docker          Dockerfile multi-stage dell'immagine di produzione
scripts         backup cifrato su R2, strumenti per lo sviluppo della UI
plugin          plugin per Claude Code e Cowork: server MCP e skill «spesa della settimana»
docs            ADR con indice, procedura della demo, ripristino del backup, workflow con l'AI, una feature d'esempio
render.yaml     configurazione di Render come codice (.railway resta fino alla disdetta)
```

Stack: Python 3.13, `uv` workspaces con un solo lock e versioni esatte, NiceGUI 4.2, FastAPI, SQLAlchemy 2 async con Alembic, LangGraph 1.2, Supabase (Postgres, pgvector, Auth, Storage, regione Francoforte), Render (Francoforte). Il glossario dei termini usati nel codice è in [GLOSSARY.md](GLOSSARY.md); l'interfaccia «Scaffale» è descritta in [DESIGN.md](DESIGN.md).

### Scelte tecniche meno scontate

- **NiceGUI 4.0:** l'interfaccia è in Python, renderizzata dal server e montata su FastAPI nello stesso processo (`ui.run_with`), quindi il login resta lato server e il browser non porta token; solo il connettore MCP ne usa (ADR 0038) ([ADR 0008](docs/adr/0008-login-lato-server.md)). Adottata pochi giorni dopo il rilascio, con rischio accettato: versione pinnata, regole della 4.0 in `CLAUDE.md`, ritorno alla 3.19 solo per un bug bloccante documentato ([ADR 0003](docs/adr/0003-nicegui-4.md)). Il prezzo è un solo worker uvicorn.
- **Supabase:** un unico servizio gratuito in UE (Francoforte) con Postgres, `pg_trgm`, pgvector, Auth e Storage; dati, coda dei lavori, checkpoint di LangGraph e vettori stanno nello stesso database (SPEC §7).
- **pgvector a scansione esatta invece di Chroma o di un indice HNSW:** gli embedding stanno accanto alle offerte nello stesso Postgres, senza un servizio in più da tenere allineato; con poche migliaia di offerte la ricerca esatta basta ([ADR 0010](docs/adr/0010-matching-trigrammi.md), [ADR 0031](docs/adr/0031-chat-mistral-tool-sola-lettura.md)).

## 4. Scelte AI

### Provider proprio

Le chiamate ai modelli passano da un'interfaccia `Provider` scritta nel progetto, con un'implementazione Anthropic e una Mistral sugli SDK ufficiali, più una compatibile OpenAI usata solo dall'eval per provare altri fornitori via OpenRouter. Niente LiteLLM né `init_chat_model`: una sola strada, facile da tracciare e da registrare nelle cassette dei test ([ADR 0012](docs/adr/0012-provider-proprio.md)). Il fornitore si sceglie con tre variabili (`VISION_PROVIDER`, `TEXT_PROVIDER`, `CHAT_PROVIDER`); con `mistral` ovunque i dati restano in UE.

### Modelli in produzione e perché

| Compito | Modello | Perché |
|---|---|---|
| Estrazione di scontrini e pagine di volantino | Claude Haiku 5.5, effort `medium`, structured output | Scelta della SPEC (§3.2, appendici A e B), confermata dall'eval senza un confronto equo con Mistral (vedi sotto); 0,0018 $ a scontrino nel [report del 9/12](eval/reports/report-finale-2026-12-09.md) |
| Matching delle righe ai prodotti e ai gruppi | Claude Haiku 5.5, effort `xhigh` | Su 6 giri ripetuti: F1 prodotto 86% ± 3,5 contro 52% ± 5 di Mistral Small 4 e 72% ± 14 di Haiku a effort `medium`, restando sotto i 5 centesimi a rigioco del golden set ([ADR 0027](docs/adr/0027-matching-con-haiku.md)) |
| Chat sui dati | Claude Haiku 5.5, effort `low` | Una domanda corretta in più di Mistral Small 4 sullo stesso golden set (23 su 23 contro 22 su 23), a costo simile; in produzione dall'8/12 ([ADR 0031](docs/adr/0031-chat-mistral-tool-sola-lettura.md)) |
| Ricerca nei volantini (RAG) | `mistral-embed` su pgvector, ricerca esatta senza indice | Nessun fornitore in più; con poche migliaia di offerte un indice HNSW non serve ([ADR 0010](docs/adr/0010-matching-trigrammi.md)) |

**Perché Haiku per la vision.** La scelta viene dalla SPEC: le verifiche del 7/11 davano a Mistral Small 4 benchmark OCR deboli e cifre inventate su foto reali (appendice A), e il default vision è Haiku con trasferimento negli USA dichiarato (appendice B). L'eval non ha un confronto equo per ribaltarla né per confermarla: il report del 9/12 giudica **non equo** Haiku contro Mistral Small 4 sugli scontrini, perché 2 giri Mistral su 3 erano parziali (429 e output non valido) e gli scontrini mancanti contano come estrazione vuota. Si può dire solo che Mistral lascia spesso la data vuota (al più 1 data giusta su 10 in ogni giro). Il confronto equo con Opus 5.5 (stesso prompt, 3 giri) dà a Opus meno cifre errate (3,2% contro 16,8%) a circa 32 volte il costo; via OpenRouter nessun modello ha fatto meglio di Haiku (6/12). La SPEC stimava ~0,0004 $ a foto; il report misura 0,0018 $.

Le versioni dei modelli sono fissate, mai `-latest`, e un modello uscito da meno di 30 giorni entra solo nell'eval, non in produzione ([ADR 0002](docs/adr/0002-no-new-models-in-prod.md)). Il prezzo per token non è il criterio di scelta: contano accuratezza, affidabilità del fornitore e residenza dei dati.

### Il modello propone, il codice decide

- **Estrazione:** il modello restituisce solo JSON validato da uno schema Pydantic, senza campi di pagamento. Il codice controlla che la somma delle righe torni col totale e, se non torna, rifà la richiesta indicando la discrepanza.
- **Matching:** prima le regole (righe che non sono prodotti), poi gli alias già confermati, poi la somiglianza a trigrammi (`pg_trgm`); il modello sceglie tra i primi 10 candidati solo nei casi incerti, e sotto la soglia bassa crea un prodotto nuovo, che la persona rivede dopo in `/revisione` ([ADR 0010](docs/adr/0010-matching-trigrammi.md), [ADR 0021](docs/adr/0021-matching-a-catalogo-vuoto.md)).
- **Magazzino, verdetto e lista:** nessun modello. Il prezzo di riferimento è la mediana di quanto la famiglia ha pagato negli scontrini, mai una media dei volantini, che contengono solo promozioni ([ADR 0006](docs/adr/0006-prezzo-di-riferimento.md)). Nessuna libreria di forecasting in produzione: con pochi acquisti per prodotto bastano regole spiegabili ([ADR 0009](docs/adr/0009-ricalcolo-notturno-in-process.md)).

### Workflow con approvazione

La lista ottimizzata è un **workflow con approvazione** in LangGraph, non un agente autonomo: un grafo fisso e deterministico (`stima_fabbisogno → genera_lista → confronta_offerte → ottimizza_carrello → approvazione`) che si ferma con `interrupt()` e salva lo stato in un checkpoint su Postgres. La persona approva, modifica (il grafo riparte da `genera_lista`) o scarta. Prima dell'approvazione la lista non produce effetti: il primo nodo riallinea le stime del magazzino (un ricalcolo idempotente, lo stesso della notte) e la riga della proposta nasce in stato «proposta»; solo dopo la risposta della persona il grafo scrive la lista approvata o scartata ([ADR 0026](docs/adr/0026-lista-ottimizzata.md)). Nessun nodo chiama un modello.

**Dove c'è LangGraph e dove no.**

| Parte | Come è fatta | Perché |
|---|---|---|
| Lista con approvazione | grafo LangGraph, `interrupt()` e checkpoint su Postgres | serve una pausa lunga, con ripresa e ciclo «modifica → ricalcola», che sopravviva a un riavvio o a un deploy |
| Estrazione e matching | lavori in una coda su Postgres (lease, tentativi, costi registrati sul lavoro) | la durabilità serve a livello di lavoro, e quote e tetti si contano dai lavori ([ADR 0020](docs/adr/0020-bozza-nel-job.md), [ADR 0030](docs/adr/0030-guardrail-contati-dai-job.md)) |
| Chat | ciclo proprio di al più 4 giri di tool, dentro una sola richiesta | dura pochi secondi e non ha pause né riprese: un checkpoint non avrebbe niente da riprendere ([ADR 0031](docs/adr/0031-chat-mistral-tool-sola-lettura.md)) |
| Magazzino, verdetto, ottimizzazione | funzioni pure in `packages/core` | nessun modello, decisioni deterministiche e testate |

### Chat sui dati

La chat ha cinque tool, tutti **in sola lettura**: acquisti, offerte valide, confronto dei prezzi tra catene, magazzino e ricerca semantica nei volantini (RAG, anche sulle offerte non abbinate a un prodotto). Il modello sceglie tool e argomenti, validati con Pydantic; i calcoli li fa il codice, e le «Fonti» sotto ogni risposta le costruisce il codice dai risultati dei tool, mai il modello. Nessun tool scrive nel database.

**Dentro il proprio assistente:** un server MCP (`/mcp`) dà a Claude le stesse letture della chat, più la lista approvata e la bozza di uno scontrino fotografato, che si conferma nell'app. Il modello è quello dell'account dell'utente. L'accesso è OAuth 2.1 con consenso; `user_id` viene dal token, mai dagli argomenti ([ADR 0038](docs/adr/0038-connettore-mcp.md)). Versione privata, spenta senza `MCP_INDIRIZZO`; il plugin è in [`plugin/`](plugin/README.md).

**Memoria della chat:** al modello vanno gli ultimi 10 messaggi della conversazione, solo il testo di domande e risposte; i risultati dei tool non si conservano, quindi una domanda di seguito rilancia i tool.

### Pagina «Come funziona»

`/come-funziona` mostra dentro l'app il grafo LangGraph generato dal codice, la pipeline dalla foto alla lista, i modelli configurati e i guardrail. Ogni lavoro mostra accanto al risultato modello, tempo e costo.

![Pagina «Come funziona»: per ogni passo della pipeline chi decide, tra modello, codice e persona](docs/img/come-funziona.png)

## 5. Valutazione

`make eval` (a mano, mai in CI) fa un giro completo coi modelli di produzione e scrive un report unico; il più recente è [report-finale-2026-12-09.md](eval/reports/report-finale-2026-12-09.md). Comandi, formato e quale degli altri report leggere in [eval/README.md](eval/README.md).

| Modulo | Su cosa | Risultato | Incertezza |
|---|---|---|---|
| Estrazione scontrini (Haiku 5.5) | 10 scontrini, 78 righe, **un giro** | cifre errate sulle righe allineate **0,0%**; righe non allineate 17,9%; tasso complessivo 29,4% | IC 95% bootstrap per scontrino: 0,0–0,0%; 1,5–47,2%; 2,8–62,3%. Tra giri il tasso varia: 16,8 ± 17,0 su 3 giri (5/12), 21,9% l'8/12, 29,4% il 9/12 |
| Estrazione volantini (Haiku 5.5) | 7 pagine, 50 offerte, **un giro** | precision 100%, recall 100% (gate: prezzo al centesimo e nome simile); severa, tutti i campi uguali: 28% | Wilson 95%: 92,9–100%; su 3 giri (5/12) gate 100 ± 0, severa 34 ± 7,2 |
| Matching (Haiku 5.5 `xhigh`) | 78 righe, 50 coppie | F1 prodotto 84,8% (recall 100%), F1 gruppo 76,1% | un giro; su 6 giri 86% ± 3,5 (ADR 0027) |
| Magazzino «finito sì/no» | simulatore, 20 semi × 20 famiglie | recall «finito» 81,9%, precision 32,8%, accuratezza 82,9% contro 90,8% della baseline «mai finito» | ± 6,6; ± 4,5; ± 2,5 contro ± 1,4 (dev. std. tra semi) |
| Verdetto sulle offerte | simulatore, 20 semi | «conviene» precision 97,9%, recall 82,6%; 84,0% delle offerte con un prezzo di riferimento | ± 1,0; ± 2,0; ± 1,6 |
| Carrello | simulatore, 20 semi | risparmio vero 4,7% (22,19 €) alla soglia di viaggio di 5 €; 12,2% (62,71 €) senza soglia | ± 2,0 (2,5–10,7%); ± 1,8 |
| Chat | 23 domande, 3 giri per modello | Haiku 5.5 100% corrette, Mistral Small 4 95,7%; la domanda d'iniezione (una sola) respinta in tutti e 3 i giri, dopo aver corretto il prompt proprio su quella domanda | nessuna varianza tra giri; domande viste mentre si scriveva il prompt |

**Cifre errate.** Il 29,4% non vuol dire che il modello sbaglia un numero su tre. Sulle righe che si allineano con l'annotazione le cifre sbagliate sono **0,0%**; il resto viene da righe che non si allineano, quasi sempre per un testo della riga scritto in modo diverso dall'annotazione, che lo scorer confronta carattere per carattere: una riga così conta come mancante più inventata anche con il prezzo giusto.

**Un giro solo.** I numeri di estrazione della tabella vengono da un giro di `make eval`. Tra un giro e l'altro il tasso di cifre errate di Haiku cambia molto: 16,8% ± 17,0 su 3 giri il 5/12 (da 4,8% a 36,2%), 21,9% l'8/12, 29,4% il 9/12. Il bootstrap ricampiona gli scontrini di un giro e non copre questa varianza tra giri: l'incertezza vera è più larga dell'intervallo in tabella.

**F1 prodotto su 14 coppie.** L'F1 del matching è a coppie: conta le coppie di righe che sono lo stesso prodotto. Nelle 78 righe del golden set i prodotti distinti sono 60 e solo 9 tornano più di una volta: le coppie attese sono **14** (47 per il gruppo). Una coppia sbagliata in più o una mancata sposta l'F1 di 3–6 punti: tra 84,8% e 93,3% ci sono tre coppie. Il risultato solido dei 6 giri è la variabilità, scesa da 59–85% (`medium`) a 85–93% (`xhigh`), più della differenza tra le medie.

**Matching senza modello.** Il 14,1% del report non è un F1: è la quota di righe risolte senza chiamare il modello (regole «non prodotto» 9,0%, alias 5,1%, trigrammi 0,0%). Il golden set parte da un catalogo quasi vuoto, quindi i trigrammi non trovano candidati buoni e il 76,9% delle righe finisce al modello come «prodotto nuovo»; la quota senza modello dovrebbe crescere con gli alias, ma su 10 scontrini resta bassa.

**Magazzino e baseline.** Una baseline che dice sempre «in casa» ha un'accuratezza più alta dell'app (90,8% contro 82,9%), perché il giorno della misura è finito circa un gruppo su dieci. Per questo l'accuratezza non è la metrica giusta: a chi fa la spesa serve sapere cosa manca, e la baseline non trova nessun prodotto finito (recall 0%), mentre l'app ne trova 8 su 10. Il prezzo è nei falsi allarmi: due «probabilmente finito» su tre sono ancora in casa, molti al livello 0, dove la stima viene da una durata tipica e non dai consumi della famiglia.

Magazzino, verdetto e carrello sono misurati su **famiglie simulate** con consumi e prezzi veri nascosti ([ADR 0033](docs/adr/0033-simulatore-di-famiglie.md)): dicono quanto le regole dell'app recuperano quelle del simulatore, senza errori di estrazione né di matching, non quanto valgono su famiglie vere. Il riepilogo in testa al report e le sezioni per livello usano il solo seme 1 (per esempio accuratezza 83,0%, risparmio 15,26 €); questo README usa le medie su 20 semi della sezione «Simulatore su più semi» dello stesso report. La chat è misurata con scorer deterministici a tolleranza numerica, senza RAGAS e senza un modello giudice: una risposta giusta con una frase inventata accanto passa ([ADR 0035](docs/adr/0035-eval-senza-ragas-scorer-a-tolleranza.md)). Il golden set è piccolo, di una sola famiglia e precompilato da un modello, poi verificato a mano; il report elenca queste minacce alla validità e indica quali confronti tra modelli sono equi e quali no.

## 6. Guardrail e privacy

### Guardrail

- **Prompt injection da immagini e PDF:** il modello produce solo JSON validato, con controlli di intervallo sui numeri; nessuna azione con effetti dipende dal contenuto estratto. I tool della chat sono in sola lettura; l'unica domanda d'iniezione del golden set è respinta in 3 giri su 3, ma il prompt è stato corretto su quella stessa domanda (l'8/12 Haiku la respingeva 2 volte su 3, Mistral mai): è un controllo, non una misura.
- **Costi:** tetti applicativi giornalieri, contati dai costi registrati sui lavori e sui messaggi della chat: 1 $ per utente, lavori in coda compresi, e un allarme a 5 $ per tutti, oltre il quale anche i lavori in coda aspettano il giorno dopo ([ADR 0030](docs/adr/0030-guardrail-contati-dai-job.md)). Per utente, ogni giorno, 180 pagine di volantino, 15 scontrini e 60 domande in chat. Tetto, allarme e quote di pagine e scontrini si cambiano da variabili d'ambiente. In più i tetti mensili nelle console dei fornitori e due interruttori (`CARICAMENTO_SCONTRINI`, `CARICAMENTO_VOLANTINI`) per spegnere i caricamenti senza deploy.
- **Demo:** stessi tetti di spesa; al posto delle quote, 30 lavori al giorno, contati sui soli caricamenti (uno scontrino o una pagina di volantino vale 1), e 40 domande in chat.
- **Abuso:** registrazione chiusa; 10 caricamenti all'ora per utente; al più 10 bozze e 3 volantini da confermare insieme; 150 righe per scontrino; in chat 6 domande al minuto e una risposta alla volta; 5 MB per foto, 25 MB per PDF e 40 MB in tutto per caricamento, controllati dal server ([ADR 0044](docs/adr/0044-limiti-dei-caricamenti.md)); file accettati solo con una sessione aperta; accesso bloccato dopo 5 tentativi in 15 minuti per indirizzo ed email, e dopo 30 per solo indirizzo; dopo 10 errori su una stessa email ogni tentativo aspetta prima di essere provato; un conto si può bloccare e chi è dentro esce entro due minuti ([ADR 0042](docs/adr/0042-sessione-su-postgres.md)); un assistente collegato vale al più 180 giorni e le registrazioni dei client hanno un tetto orario ([ADR 0038](docs/adr/0038-connettore-mcp.md)).
- **Allergie:** nella lista il filtro è *fail-closed*: un prodotto con attributi non verificati è escluso e segnato «da verificare». La pagina delle offerte e la chat non applicano le esclusioni.

### Privacy

- **Minimizzazione** ([ADR 0007](docs/adr/0007-minimizzazione.md)): l'immagine viene ridotta e ricodificata senza metadati (niente posizione né dispositivo); lo schema di estrazione non chiede dati di pagamento; una redazione a regex toglie dal JSON PAN mascherati, codici fiscali e codici fedeltà prima di salvarlo e prima delle tracce.
- **Cosa va negli USA:** con la configurazione di produzione ad Anthropic (USA, clausole contrattuali standard) vanno le immagini di scontrini e volantini, le righe da abbinare nel matching ([ADR 0027](docs/adr/0027-matching-con-haiku.md)) e le domande della chat con i risultati dei tool ([ADR 0031](docs/adr/0031-chat-mistral-tool-sola-lettura.md)). Il ritaglio manuale non è stato realizzato: se la foto comprende la zona del pagamento, arriva anche quella. Con `VISION_PROVIDER`, `TEXT_PROVIDER` e `CHAT_PROVIDER` a `mistral` tutto resta in UE, con risultati peggiori nei confronti equi dell'eval (matching e chat; per la vision il confronto non è equo).
- **Conservazione:** l'originale caricato vive al massimo 7 giorni ed è eliminato alla conferma; restano i dati strutturati e l'estrazione grezza redatta. Su richiesta (`/privacy`), la cancellazione dell'account comprende dati e file.
- **Tracce:** LangSmith nella regione EU, con input e output nascosti.
- **Pagina `/privacy`** pubblica: titolare, finalità, conservazione, diritti e fornitori con i link ai DPA (Supabase, Render, Anthropic, Mistral, OpenRouter solo per l'eval, LangSmith, Cloudflare R2).
- **Repo pubblico:** niente foto di scontrini, immagini di volantini né cassette registrate su dati reali; le cassette dei test usano immagini sintetiche. Stanno invece nel repo, per scelta ([ADR 0011](docs/adr/0011-operativita-ridotta.md), precisazione del 25/11), le **annotazioni** del golden set in `eval/golden/`: per gli scontrini veri contengono catena, data, ora, totale e righe acquistate. Le chiavi sono solo in variabili d'ambiente, con gitleaks e la push protection di GitHub.

## 7. Costi, deploy, backup

### Costo per operazione (misurato)

Dal report del 9/12, in dollari, con i modelli di produzione.

| Operazione | Costo medio | Tempo medio | Fonte |
|---|---|---|---|
| Estrazione di uno scontrino | 0,0018 $ | 6,4 s | 10 scontrini |
| Matching di uno scontrino (circa 8 righe) | 0,0033 $ | 24 s | rigioco di 78 righe a 0,033 $ |
| Estrazione di una pagina di volantino | 0,0017 $ | 10,9 s | 7 pagine |
| Una domanda in chat, embedding compreso | 0,0008 $ | 2,6 s | 23 domande a 0,019 $ per giro |
| Un giro completo di `make eval` | 0,17 $ | — | Anthropic 0,12 $, Mistral 0,05 $ |

Uno scontrino costa quindi circa mezzo centesimo dalla foto al magazzino. Il matching delle offerte di un volantino non è misurato a parte. Un volantino già letto per intero da un altro account (stesso identico file, stessa catena e date) non si rilegge: le offerte si copiano e si paga solo la testata e l'abbinamento ai propri prodotti ([ADR 0036](docs/adr/0036-riuso-della-lettura-dei-volantini.md)). Il simulatore delle famiglie non chiama modelli e costa zero.

### Costi reali

| Voce | Stima della SPEC (§6) | Reale |
|---|---|---|
| Anthropic, al mese | 1–2 $ | 14,15 $ dal 10/11 al 9/12 per tutta l'organizzazione, sviluppo ed eval compresi; tolti gli 8,43 $ dei confronti del 5/12 restano circa 5,70 $ (console, 9/12) |
| Mistral, al mese | 1–2 $ | 0,25 € dall'1/12 al 9/12, 640 richieste (console, 9/12) |
| Railway Hobby, 1 servizio sempre acceso, al mese (fino al passaggio a Render, piano gratuito, ADR 0048) | 5–8 € | 6,10 $ con l'IVA; la fattura dell'8/12 era di 1,10 $ solo per un credito di 5 $ |
| Supabase Free, LangSmith Developer, GitHub Actions, Cloudflare R2 | 0 | 0 (piani gratuiti) |
| Un giro di `make eval` | < 1 $ | 0,13 $ l'8/12, 0,17 $ il 9/12 (report finali) |
| Giri ripetuti per confrontare i modelli | — | 8,43 $ il 5/12 (Opus 5,74, Sonnet 2,39, Haiku 0,18, Mistral 0,11, su credito promozionale), 2,40 $ spesi davvero su OpenRouter il 6/12 (lo script ne stimava 1,30: alcuni fornitori non contano le immagini) |

### Deploy

L'immagine Docker multi-stage costruita con `uv` va su Render (Francoforte, piano gratuito) a ogni merge su `main` che cambia il codice, non i soli documenti; `main` è protetto: ci si arriva solo da pull request con la CI verde ([ci.yml](.github/workflows/ci.yml): ruff, pytest con cassette e senza rete, test di integrazione su un Postgres usa e getta, build dell'immagine). La configurazione del servizio (una replica, healthcheck su `/vivo`, che non tocca il database) sta in [render.yaml](render.yaml) ([ADR 0048](docs/adr/0048-hosting-su-render.md)); il dominio si aggiunge nella console. Le pull request pronte si uniscono insieme in un solo deploy, perché ogni deploy ricarica le pagine aperte e interrompe le estrazioni in corso. Il deploy automatico è stato spento dal 18 al 25/12, attorno alla presentazione ([ADR 0011](docs/adr/0011-operativita-ridotta.md)). UptimeRobot controlla `/health`, che prova anche il database, e così tiene sveglio il servizio gratuito. Una sentinella ([sentinella.yml](.github/workflows/sentinella.yml)) cerca ogni mezz'ora ciò che `/health` non vede, come i lavori falliti o fermi in coda, e avvia Claude, che cerca la causa e prepara una PR in bozza ([ADR 0040](docs/adr/0040-sentinella-che-avvia-claude.md)).

### Backup e ripristino

Ogni settimana un workflow di GitHub Actions ([backup.yml](.github/workflows/backup.yml), [scripts/backup.sh](scripts/backup.sh)) esporta lo schema `public`, lo cifra con `age` e lo carica su Cloudflare R2 (UE), con 30 giorni di conservazione; mai negli artifact del repo pubblico. A backup caricato un ping a healthchecks.io avvisa se il workflow smette di partire ([ADR 0016](docs/adr/0016-heartbeat-del-backup.md)). Fuori dal backup restano `auth` (due utenti, ricreabili a mano) e lo Storage (gli originali vivono al massimo 7 giorni). Il ripristino è stato provato su un progetto separato il 30/11, sullo schema di allora (prima delle migrazioni di lista, magazzino e chat); la procedura è in [docs/ripristino.md](docs/ripristino.md).

## 8. Limiti, lavoro futuro, avvio in locale

### Promesso nella SPEC e fatto

| Promesso nella SPEC | Fatto |
|---|---|
| Golden set di 30 scontrini, 10 pagine di volantino e 200 righe di matching (§5) | 10 scontrini, 7 pagine, 78 righe e 50 coppie ([ADR 0021](docs/adr/0021-matching-a-catalogo-vuoto.md)) |
| RAGAS sulle domande della chat sui volantini (§5) | no: scorer deterministici a tolleranza ([ADR 0035](docs/adr/0035-eval-senza-ragas-scorer-a-tolleranza.md)) |
| Colonna Qwen via OpenRouter nell'eval (§3.2) | sì: `qwen3-vl-8b-instruct` con altri modelli via OpenRouter, il 6/12 |
| Bot Telegram e alert su Telegram | no: gli scontrini entrano dall'app web, anche dall'icona sulla schermata Home del telefono ([ADR 0045](docs/adr/0045-scontrino-in-due-tocchi.md)), o dal connettore MCP; il monitoraggio usa LangSmith, UptimeRobot, la sentinella, i tetti di spesa e il ping del backup |
| Notebook di forecasting (statsforecast, Chronos-2, Timestral) | no |
| Ritaglio manuale della foto (§3.1) | no: l'immagine intera, ridotta, va al provider ([ADR 0007](docs/adr/0007-minimizzazione.md)) |
| Test Playwright sulle pagine critiche (§7, rischio 13) | no: test delle pagine col plugin `user` di NiceGUI, senza browser |
| CI con mypy e test di integrazione (§8) | in parte: la CI esegue ruff, i test unitari con cassette, i test di integrazione su un Postgres usa e getta (dal 29/12) e la build dell'immagine; mypy no |
| Immagine su GHCR (§8) | no: Render costruisce dal Dockerfile |
| `apps/worker` e `apps/bot` separati (§7) | no: coda e ricalcolo notturno vivono in `apps/web`, nello stesso processo; il bot non è stato fatto |
| LangChain (§7) | no: solo LangGraph e LangSmith; i modelli passano dal `Provider` proprio ([ADR 0012](docs/adr/0012-provider-proprio.md)) |

### Limiti

- **Golden set piccolo e di una famiglia:** 10 scontrini (nessuno Eurospin o Coop), 7 pagine di volantino, 78 righe di matching, precompilati da un modello e verificati a mano; gli intervalli sono larghi e i numeri di estrazione sono di un giro solo.
- **Simulatore:** magazzino, verdetto e carrello sono misurati su famiglie simulate, senza errori di estrazione né di matching.
- **Magazzino al livello 0:** con un solo acquisto la stima viene da una durata tipica e produce molti falsi «finito».
- **Deploy con l'app aperta:** la sessione resta ([ADR 0042](docs/adr/0042-sessione-su-postgres.md)), ma la pagina si ricarica e quello che non era salvato si perde.
- **Matching:** golden set annotato durante l'implementazione, non prima; l'apprendimento dagli alias è visibile ma ancora debole sui 10 scontrini.
- **Esclusioni alimentari:** gli attributi derivano dal nome del prodotto, non dagli ingredienti, e non sostituiscono la lettura dell'etichetta.
- Gli altri seguiti aperti (concorrenza con più worker, resi in magazzino, messaggi d'errore mancanti) sono in [BACKLOG.md](BACKLOG.md).

### Cosa rifarei

- Annotare il golden set prima del codice e tenerne una parte da parte: prompt `chat-v3` e `volantino-v2` sono misurati sugli stessi dati usati per scriverli.
- Ripetere i giri fin dal primo eval: un giro solo di matching (84,8%) è sembrato migliore di quanto fosse (72,1% ± 14,0 su 6 giri a effort `medium`).
- Tenere fin dall'inizio le sessioni su Postgres e non solo su file nel container: fino al ticket S5-9 ogni deploy faceva uscire gli utenti.

### Lavoro futuro (SPEC §1)

Agente che compila il carrello online (solo sul proprio account, mai il pagamento); download automatico dei volantini; lettura della scadenza reale dalla foto della confezione; misura dello spreco; deploy self-hosted su VPS; import della cronologia degli scontrini digitali dalle app delle catene; minimo storico e ritorno delle promozioni quando lo storico basta; un runtime per l'assistente sempre acceso.

### Avvio in locale

Servono Python 3.13, [`uv`](https://docs.astral.sh/uv/) e un progetto Supabase (o un Postgres con `pg_trgm` e `vector`).

```bash
uv sync --frozen
cp .env.example .env   # poi compilare i valori: ogni variabile è commentata nel file
uv run --env-file .env alembic -c packages/db/alembic.ini upgrade head
uv run --env-file .env python -m spesometro_api
```

L'app risponde su `http://localhost:8000`; `/health` dice se è viva e se il database risponde. Le variabili sono descritte in [.env.example](.env.example).

```bash
uv run pytest            # senza rete e senza chiavi: le chiamate ai modelli sono cassette registrate
uv run ruff check .
uv run ruff format --check .
uv run pytest -m integration   # Postgres usa e getta in Docker: fuori dal default, in CI nel job `integration`
```

### Come è stato scritto

Il codice è scritto con un assistente AI (Claude Code) sotto la guida di [SPEC.md](SPEC.md) e [CLAUDE.md](CLAUDE.md); le commit lo dichiarano con `Co-Authored-By`. Il metodo (grill, spec, ticket, implementazione, code review, revisioni con un secondo modello, deploy raggruppati) è descritto in [docs/ai-workflow.md](docs/ai-workflow.md). I ticket di dettaglio sono note locali fuori da git: per questo le commit citano numeri di ticket che su GitHub non si aprono. Una feature è pubblicata per intero come esempio, con grill, spec e ticket: [docs/esempio-feature/lista-ottimizzata/](docs/esempio-feature/lista-ottimizzata/).
