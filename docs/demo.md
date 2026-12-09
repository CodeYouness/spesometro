# Account demo: reseed prima della presentazione

Procedura per riscrivere lo storico sintetico dell'account demo (ADR 0028) e dare alle sue offerte gli embedding della chat (ADR 0031). Va fatta **due volte**: il **14/12** (prova generale) e la **sera del 18/12**, dopo l'ultimo hotfix e prima della presentazione del 19/12 (ADR 0011).

> Le credenziali dell'account demo non stanno qui né nel README (ADR 0011): sono nel password manager.

## Prima di iniziare

- `.env` locale con `DATABASE_URL` della produzione, **session pooler porta 5432** (ADR 0001), e `DEMO_USER_ID` uguale all'UUID dell'account demo in Supabase Auth.
- L'app su Railway accesa: gli embedding li calcola il suo worker, non il comando.
- Tutti i comandi partono dalla root del repo.

## 1. Reseed

```bash
(set -a; source .env; set +a; uv run python -m spesometro_db.demo "$DEMO_USER_ID")
```

Senza `--oggi` lo scenario finisce ieri (ora italiana) e i volantini valgono la settimana corrente; di venerdì valgono fino alla domenica della settimana dopo, quindi un seed del 18/12 resta valido fino al 27/12. Il comando cancella i dati dell'account demo (comprese le liste e i loro checkpoint) e li riscrive in una transazione, poi ricalcola il magazzino. Non scrive `Job` e non chiama modelli: la quota «n/30 lavori oggi» resta com'era.

L'uscita è un riepilogo di conteggi: 35 gruppi, una ventina di scontrini, oltre 30 offerte e il numero dei gruppi da comprare. Un errore «DEMO_USER_ID» vuol dire che l'UUID non coincide: non è stato scritto nulla.

## 2. Embedding delle offerte

```bash
(set -a; source .env; set +a; uv run python -m spesometro_db.embedding)
```

Accoda un `Job` `embedding_offerte` per ogni utente con offerte valide senza vettore; lo esegue il worker dell'app entro qualche secondo. Senza questo passo la ricerca nei volantini della chat non trova le offerte della demo fino al ricalcolo notturno delle 3.

## 3. Controllo

Entra con l'account demo e verifica:

- la fascia «Account demo» con «0/30 lavori oggi» (o i lavori già fatti oggi);
- `/revisione`: 4 abbinamenti a confidenza media (lenticchie e latte Eurospin, yogurt e prosciutto Coop);
- `/lista`, «Proponi»: Lidl più Eurospin con risparmio di almeno 5 €, Coop scartata sotto soglia; acqua 18 L da Eurospin (le due confezioni dell'offerta), latte sotto i 4 L;
- `/chat`: «A quanto è il latte in offerta da Eurospin questa settimana?» trova l'offerta.

Il copione è coperto da `packages/db/tests/integration/test_demo_copione.py`, compreso il caso del seed del 18/12 letto il 19/12: se un test cambia, si ritocca `spesometro_db.demo.scenario`, non la procedura.

## Il giorno della presentazione

Niente reseed il 19/12: le date sono relative al seed della sera prima, e il magazzino si ricalcola da solo all'apertura delle pagine e alle 3 di notte. Se durante la prova si sporca la demo (scontrini caricati dal vivo, liste approvate), si rifà il passo 1 e il passo 2.
