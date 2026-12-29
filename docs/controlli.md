# Controlli in produzione, in sola lettura

Query da lanciare a mano nell'editor SQL di Supabase. Non scrivono nulla.

## Volantini finiti senza abbinamento

Quanti volantini prenderebbe il recupero orario (`recupera_abbinamenti`, ADR 0044), al più 5 per passata. **Quando:** prima di unire una PR che cambia il recupero o la fine di un volantino, e se nei log compare «abbinamento mai partito». A regime la risposta è 0.

Al posto di `DEMO_USER_ID` va l'UUID dell'account demo, che il recupero esclude.

```sql
SELECT count(*) AS volantini, count(DISTINCT f.user_id) AS utenti
FROM flyer f
WHERE f.incluso
  AND f.validita_a >= (now() AT TIME ZONE 'Europe/Rome')::date
  AND f.user_id <> 'DEMO_USER_ID'
  AND EXISTS (
    SELECT 1 FROM job j
    WHERE j.user_id = f.user_id AND j.tipo = 'estrazione_pagina_volantino'
      AND j.payload->>'flyer_id' = f.id::text AND j.stato IN ('done', 'failed'))
  AND NOT EXISTS (
    SELECT 1 FROM job j
    WHERE j.user_id = f.user_id AND j.payload->>'flyer_id' = f.id::text
      AND (j.tipo = 'matching_volantino'
           OR (j.tipo = 'estrazione_pagina_volantino' AND j.stato IN ('pending', 'running'))));
```

## Quanto spazio occupa il database

Il piano gratuito dà 500 MB all'organizzazione. La sentinella avvisa a 350, 425 e 475 (ADR 0040) e scrive i MB nel log a ogni giro. **Quando:** prima di una pulizia nuova, o dopo un avviso, per sapere quale tabella cresce.

```sql
SELECT relname AS tabella, pg_size_pretty(pg_total_relation_size(oid)) AS spazio, reltuples::bigint AS righe
FROM pg_class
WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
ORDER BY pg_total_relation_size(oid) DESC
LIMIT 10;
```
