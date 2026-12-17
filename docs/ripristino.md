# Ripristino del backup

Procedura per riportare lo schema `public` da un backup su Cloudflare R2 a un database Supabase (SPEC §8, ADR 0011). Il backup lo produce `scripts/backup.sh`, lanciato ogni domenica dal workflow `Backup` o a mano.

> **Mai sul progetto di produzione.** Si ripristina sempre su un progetto Supabase **vuoto**. Se si deve sostituire la produzione, prima si prova qui, poi si decide.

## Cosa c'è nel backup e cosa no

- Due file per ogni backup, con lo stesso istante UTC nel nome:
  - `spesometro-public-AAAAMMGGTHHMMZ-schema.sql.age`: la struttura di `public` (tabelle, vista, indici, RLS);
  - `spesometro-public-AAAAMMGGTHHMMZ-data.sql.age`: i dati di `public`, compresa `alembic_version`.
- **Fuori:** `auth` (gli utenti vanno ricreati a mano in Supabase Auth **con gli stessi UUID**, ADR 0014), Storage (le foto originali vivono al massimo 7 giorni), roles.
- Bucket `spesometro-backups` (giurisdizione UE), retention 30 giorni.

## Prima di iniziare

- **Chiave privata `age`** (`AGE-SECRET-KEY-1…`): nel password manager, più una copia offline. Non sta né su GitHub né su Railway né nel repo.
- Le variabili `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` e `R2_ENDPOINT` del `.env` locale.
- Strumenti: AWS CLI, `age`, `psql` (su macOS: `brew install awscli age libpq`; `psql` sta in `/opt/homebrew/opt/libpq/bin/`). Senza `psql` locale va bene anche quello dell'immagine Docker `public.ecr.aws/supabase/postgres`, passando la stringa con `-e RESTORE_DATABASE_URL` e montando la cartella dei file.
- Un progetto Supabase **nuovo e vuoto** (Free, regione Central EU – Frankfurt). Dal pannello copia la stringa del **session pooler, porta 5432** (ADR 0001), con la password percent-encoded. Il prefisso dell'host (`aws-0`, `aws-1`…) cambia da progetto a progetto: va copiato, non dedotto da quello della produzione. Il progetto appena creato può impiegare qualche minuto prima di accettare connessioni (`tenant/user … not found`).

Tutti i comandi partono dalla root del repo; i file in chiaro stanno in una cartella a parte, fuori dal repo.

## 1. Scaricare i due file

Elenca i backup e scegli l'istante (di solito il più recente):

```bash
(set -a; source .env; set +a; export AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID" AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY" AWS_DEFAULT_REGION=auto; aws s3 ls s3://spesometro-backups/ --endpoint-url "$R2_ENDPOINT")
```

Scarica i due file di quell'istante (sostituisci `AAAAMMGGTHHMMZ`):

```bash
(set -a; source .env; set +a; export AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID" AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY" AWS_DEFAULT_REGION=auto; aws s3 cp s3://spesometro-backups/ ~/ripristino/ --recursive --exclude "*" --include "spesometro-public-AAAAMMGGTHHMMZ-*" --endpoint-url "$R2_ENDPOINT")
```

## 2. Decifrare

Salva la chiave privata in `~/chiave-age.txt` (permessi `600`), poi:

```bash
cd ~/ripristino && for f in *.age; do age --decrypt --identity ~/chiave-age.txt --output "${f%.age}" "$f"; done && mv *-schema.sql schema.sql && mv *-data.sql data.sql
```

Controllo veloce: `grep -c "CREATE TABLE" schema.sql` dà almeno 13 (12 tabelle più `alembic_version`; una riga in più viene dalla funzione della RLS automatica); `grep -c alembic_version data.sql` dà almeno 1.

## 3. Ripristinare sul progetto vuoto

Metti la stringa del progetto di prova in una variabile della shell, senza scriverla in nessun file:

```bash
read -rs RESTORE_DATABASE_URL && export RESTORE_DATABASE_URL
```

Controlla che **non** sia la produzione: il riferimento del progetto (`postgres.<ref>`) deve essere diverso da quello di `DATABASE_URL` nel `.env`.

Le funzioni trigram stanno nello schema `extensions` (ADR 0014): abilita `pg_trgm` lì prima del ripristino. Al 30/11 lo schema non ha ancora indici trigram e il passo è innocuo; serve quando arriveranno.

```bash
psql "$RESTORE_DATABASE_URL" --variable ON_ERROR_STOP=1 --command 'CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA extensions'
```

**Precisazione (17/12), non ancora provata:** dalla migrazione 0008 la colonna `offer.embedding` è di tipo `extensions.vector`, e il dump del solo schema `public` non crea l'estensione. Prima del ripristino abilita anche `vector` nello stesso schema, altrimenti `schema.sql` si ferma su `offer`:

```bash
psql "$RESTORE_DATABASE_URL" --variable ON_ERROR_STOP=1 --command 'CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions'
```

Il ripristino del 30/11 è stato provato sullo schema di allora: le tabelle arrivate dopo (lista con i checkpoint di LangGraph, magazzino, chat) fanno crescere i conteggi del controllo veloce e dell'elenco al punto 4.

Poi il comando di SPEC §8, dalla cartella `~/ripristino`:

```bash
psql "$RESTORE_DATABASE_URL" --single-transaction --variable ON_ERROR_STOP=1 --file schema.sql --command 'SET session_replication_role = replica' --file data.sql
```

Con `--single-transaction` e `ON_ERROR_STOP` un errore annulla tutto: il database resta vuoto e si può riprovare.

## 4. Controlli dopo il ripristino

1. **Tabelle presenti**: le 12 tabelle (`app_user`, `exclusion`, `product_group`, `product`, `product_alias`, `group_alternative`, `flyer`, `offer`, `receipt`, `receipt_line`, `inventory_item`, `job`), più `alembic_version` e la vista `price_observation`.

   ```bash
   psql "$RESTORE_DATABASE_URL" --command '\dt public.*' --command '\dv public.*'
   ```

2. **Conteggi**: confronta qualche tabella con la produzione (lettura sola, stessa query su `DATABASE_URL`).

   ```bash
   psql "$RESTORE_DATABASE_URL" --command 'SELECT (SELECT count(*) FROM app_user) AS utenti, (SELECT count(*) FROM receipt) AS scontrini, (SELECT count(*) FROM receipt_line) AS righe, (SELECT count(*) FROM product) AS prodotti, (SELECT count(*) FROM offer) AS offerte'
   ```

3. **Revisione Alembic uguale alla testa**: le due righe devono riportare la stessa revisione.

   ```bash
   psql "$RESTORE_DATABASE_URL" --tuples-only --command 'SELECT version_num FROM alembic_version'
   ```

   ```bash
   uv run alembic -c packages/db/alembic.ini heads
   ```

Se tutti e tre tornano, il ripristino è riuscito. Annota data, istante del backup e conteggi in `WORK_LOG.md` (registro locale, fuori da git).

## 5. Pulizia

1. Cancella il progetto di prova dal pannello Supabase (Settings → General → Delete project).
2. Cancella i file in chiaro, la chiave e la variabile:

   ```bash
   rm -rf ~/ripristino ~/chiave-age.txt && unset RESTORE_DATABASE_URL
   ```

## Se si ripristina davvero

Dopo un ripristino vero (non di prova): ricrea in Supabase Auth i due utenti con gli stessi UUID di `app_user`, aggiorna `DATABASE_URL` su Railway e nel `.env` se il progetto è cambiato, e lancia a mano il workflow `Backup` per avere subito una copia del nuovo database.
