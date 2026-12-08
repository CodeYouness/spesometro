# Spesometro

Assistente per la spesa alimentare: da **foto di scontrini** e **volantini** (Lidl, Eurospin, Coop) costruisce uno storico di prezzi e acquisti, stima cosa sta per finire in casa e propone una **lista della spesa ottimizzata per catena**, che l'utente approva prima dell'uso.

> L'LLM serve per il linguaggio (estrarre, matchare, spiegare); il codice deterministico prende le decisioni. Ogni numero mostrato all'utente porta una confidenza e una fonte.

Il nome è lo stesso di un vecchio adempimento fiscale italiano, con cui il progetto non ha nulla a che fare: qui "spesometro" misura la spesa di casa.

**Stato:** in sviluppo. Progetto d'esame del Master in AI Engineering (Boolean), presentazione il 19 dicembre 2026. Questo README è provvisorio: la versione completa (costi misurati, risultati dell'eval, percorso demo) arriva con la consegna.

## Cosa c'è oggi

| Parte | Stato |
|---|---|
| Monorepo `uv`, immagine Docker unica, deploy su Railway (EU) | fatto |
| Schema dati, migrazioni Alembic async, provenienza dei dati | fatto |
| Login lato server con Supabase Auth | fatto |
| Minimizzazione: riduzione dell'immagine e redazione del JSON | fatto |
| Estrazione di scontrini e pagine di volantino (Anthropic, Mistral) | fatto |
| Golden set, scorer e report dell'eval | fatto |
| Backup settimanale cifrato su Cloudflare R2 | fatto |
| Salvataggio dello scontrino, matching, magazzino, lista | in corso |
| Account demo con storico sintetico (`python -m spesometro_db.demo`) | fatto |
| Chat sui dati: tool in sola lettura e ricerca nei volantini (`/chat`; embedding mancanti con `python -m spesometro_db.embedding`) | in corso |

L'app è su **https://spesometro.younesslijassi.com** (accesso solo con account; nessuna registrazione aperta).

L'account demo usa uno storico **sintetico**, generato da script (4 mesi di scontrini e tre volantini della settimana, nessun dato reale) e dichiarato da una fascia su ogni pagina. Le credenziali sono nel documento di consegna, non qui.

L'avanzamento ticket per ticket è in [BACKLOG.md](BACKLOG.md).

## Struttura

```text
apps/api        processo unico: FastAPI + NiceGUI montato, /health
apps/web        pagine NiceGUI, login, sessione
packages/core   dominio, regole, schemi, provider LLM, minimizzazione (senza web né DB)
packages/db     modelli SQLAlchemy async e migrazioni Alembic
eval            golden set, scorer, report dei modelli
docker          Dockerfile dell'immagine di produzione
scripts         backup cifrato su R2
docs/adr        decisioni di architettura, una per file
```

## Avvio in locale

Servono Python 3.13 e [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync --frozen
cp .env.example .env   # poi compilare i valori: ogni variabile è commentata nel file
uv run --env-file .env python -m spesometro_api
```

L'app risponde su `http://localhost:8000`; `/health` dice se è viva.

## Test e controlli

```bash
uv run pytest            # senza rete e senza chiavi: le chiamate ai modelli sono cassette registrate
uv run ruff check .
uv run ruff format --check .
```

I test marcati `integration` avviano un Postgres usa e getta in Docker e restano fuori dal default e dalla CI:

```bash
uv run pytest -m integration
```

La CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) esegue gli stessi controlli e costruisce l'immagine Docker a ogni PR.

## Documentazione

- [SPEC.md](SPEC.md): specifica completa (regole, architettura AI, guardrail, costi, calendario).
- [docs/adr/](docs/adr/): le decisioni prese e il loro motivo.
- [GLOSSARY.md](GLOSSARY.md): i termini del dominio usati nel codice.
- [DESIGN.md](DESIGN.md): l'interfaccia «Scaffale» (colori, caratteri, componenti, cosa non fare); [PRODUCT.md](PRODUCT.md) per chi è e a cosa serve.
- [eval/README.md](eval/README.md): golden set, scorer e report.
- [docs/ripristino.md](docs/ripristino.md): come si ripristina un backup.

## Come si lavora

- `main` è protetto: ci si arriva solo da pull request con la CI verde. Ogni merge su `main` va in produzione.
- I ticket di dettaglio sono note di lavoro locali (cartella `.scratch/`, fuori da git): per questo le commit citano numeri di ticket che su GitHub non si aprono. Quello che deve restare è in `BACKLOG.md`, nelle ADR e nella descrizione delle PR.
- Il codice è scritto con un assistente AI (Claude Code) sotto la guida di `SPEC.md` e di [CLAUDE.md](CLAUDE.md); le commit lo dichiarano con `Co-Authored-By`.
- Nessun dato reale nel repo: né foto di scontrini né immagini di volantini. Le cassette dei test sono registrate su immagini sintetiche.
