# eval

Golden set, scorer e report dell'estrazione e del matching. Solo sviluppo e CI: non entra
nell'immagine Docker.

- [Come annotare il golden set](COME_ANNOTARE.md)
- Comandi: `uv run spesometro-eval {scheletro,valida,report,estrai,matching,report-matching} --help`
- `esempi/`: annotazioni sintetiche (scontrino, pagina di volantino, etichette e coppie del matching)

## Matching: rigioco e report

`matching` rigioca gli scontrini del golden set (le righe annotate, non un'estrazione) in ordine
di data, a catalogo vuoto, con la stessa orchestrazione del `Job` di matching e il modello di
testo scelto (`--provider` o `TEXT_PROVIDER`, default `mistral`; chiave in `MISTRAL_API_KEY` o
`ANTHROPIC_API_KEY`). Scrive `data/predizioni/<modello>/matching/rigioco.json`, fuori da git.
`report-matching` legge i rigiochi dei modelli e scrive `eval/reports/report-matching-*.md`.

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

# 3. Report con una colonna per modello (senza --predizioni legge tutti i rigiochi in data/)
uv run spesometro-eval report-matching

# 4. Ferma il container ed elimina il suo volume
docker rm -f -v spesometro-eval-pg
```
