#!/usr/bin/env bash
# Backup ridotto dello schema `public` su Cloudflare R2 (SPEC §8, ADR 0001, 0011, 0016).
#
# Sequenza: dump di struttura e dati → controllo → cifratura con age → cancellazione
# dei file in chiaro → upload dei due .age su R2 → ping a healthchecks.io.
# Lo chiama il workflow di backup; in locale si lancia con le stesse variabili:
#
#   set -a; source .env; set +a; scripts/backup.sh
#
# Variabili richieste: DATABASE_URL (session pooler 5432, password percent-encoded),
# R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_ENDPOINT, BACKUP_AGE_RECIPIENT,
# HEALTHCHECKS_PING_URL. Facoltativa: R2_BUCKET (predefinito spesometro-backups).
# Strumenti: supabase CLI (usa Docker), age, aws CLI, curl.
#
# Niente `set -x`: i comandi non vengono stampati, così i segreti restano fuori dai log.

set -euo pipefail
umask 077

for var in DATABASE_URL R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY R2_ENDPOINT \
  BACKUP_AGE_RECIPIENT HEALTHCHECKS_PING_URL; do
  if [[ -z "${!var:-}" ]]; then
    echo "Errore: variabile $var mancante o vuota." >&2
    exit 1
  fi
done

bucket="${R2_BUCKET:-spesometro-backups}"
stamp="$(date -u +%Y%m%dT%H%MZ)"
prefix="spesometro-public-${stamp}"

# Cartella temporanea privata; cancellata a ogni uscita, anche per errore,
# così i dump in chiaro non restano sul disco.
workdir="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/backup.XXXXXX")"
trap 'rm -rf "$workdir"' EXIT

schema_sql="$workdir/${prefix}-schema.sql"
data_sql="$workdir/${prefix}-data.sql"

echo "Dump della struttura di public…"
supabase db dump --remote="$DATABASE_URL" --schema public \
  --file "$schema_sql" >/dev/null
echo "Dump dei dati di public…"
supabase db dump --remote="$DATABASE_URL" --schema public \
  --data-only --use-copy --file "$data_sql" >/dev/null

# Un dump vuoto o troncato non è un backup: niente upload e niente ping.
if ! grep -q 'CREATE TABLE' "$schema_sql"; then
  echo "Errore: la struttura non contiene nessun CREATE TABLE." >&2
  exit 1
fi
if ! grep -q 'alembic_version' "$data_sql"; then
  echo "Errore: i dati non contengono la tabella alembic_version." >&2
  exit 1
fi

echo "Cifratura con age…"
for file in "$schema_sql" "$data_sql"; do
  age --encrypt --recipient "$BACKUP_AGE_RECIPIENT" --output "${file}.age" "$file"
  rm -f "$file"
done

echo "Upload su R2 (bucket ${bucket})…"
export AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID"
export AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY"
export AWS_DEFAULT_REGION=auto
export AWS_EC2_METADATA_DISABLED=true
for file in "${schema_sql}.age" "${data_sql}.age"; do
  aws s3 cp "$file" "s3://${bucket}/$(basename "$file")" \
    --endpoint-url "$R2_ENDPOINT" --only-show-errors
  echo "Caricato $(basename "$file")"
done

# Heartbeat (ADR 0016): solo a upload riuscito, tre tentativi, nessun corpo.
# Se il ping fallisce il backup resta valido: avviso e uscita con successo.
if curl --fail --silent --max-time 10 --retry 2 --retry-all-errors \
  --output /dev/null "$HEALTHCHECKS_PING_URL"; then
  echo "Ping a healthchecks.io inviato."
else
  if [[ -n "${GITHUB_ACTIONS:-}" ]]; then
    echo "::warning::Backup caricato, ma il ping a healthchecks.io non è riuscito."
  else
    echo "Avviso: backup caricato, ma il ping a healthchecks.io non è riuscito." >&2
  fi
fi

echo "Backup completato: ${prefix}-{schema,data}.sql.age"
