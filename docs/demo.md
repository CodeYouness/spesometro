# Account demo: reseed

Procedura per riscrivere lo storico sintetico dell'account demo (ADR 0028) e dare alle sue offerte gli embedding della chat (ADR 0031). Si fa quando serve una demo pulita o quando i suoi volantini sono scaduti, non a calendario: il reseed previsto per la mattina del 19/12 non si è fatto (ADR 0028, precisazione del 18/12).

> **Il reseed cancella tutto quello che è stato caricato a mano sulla demo**, compresi i volantini veri e gli scontrini. I volantini ancora validi si ricaricano dopo: se lo stesso file è rimasto su un altro account, le offerte si copiano subito e le pagine non consumano la quota (ADR 0036).

> Le credenziali dell'account demo non stanno qui né nel README (ADR 0011): sono nel password manager.

## Prima di iniziare

- **Variabili di Railway, mai il `.env` locale:** i comandi girano con `railway run`, che passa `DATABASE_URL` (session pooler 5432, ADR 0001) e `DEMO_USER_ID` del servizio. Il 9/12 un `.env` con un `DEMO_USER_ID` diverso ha puntato il reseed su un altro utente (fermato dal vincolo unico, nessun dato perso). Il comando rifiuta un utente con più di 10 gruppi fuori dallo scenario, salvo conferma esplicita (vedi sotto).
- `railway` collegato al progetto nella cartella del repo (`railway status`).
- L'app su Railway accesa: gli embedding li calcola il suo worker, non il comando.
- Tutti i comandi partono dalla root del repo, aggiornata a `main`.

## 1. Reseed

```bash
railway run sh -c 'uv run python -m spesometro_db.demo "$DEMO_USER_ID"'
```

Senza `--oggi` lo scenario finisce ieri (ora italiana) e i volantini valgono la settimana corrente; di venerdì valgono fino alla domenica della settimana dopo, quindi un seed del venerdì vale dieci giorni e uno del lunedì sette. Il comando cancella i dati dell'account demo (comprese le liste e i loro checkpoint) e li riscrive in una transazione, poi ricalcola il magazzino. Non scrive `Job` e non chiama modelli. Con l'utente spariscono anche i suoi `Job` e le conversazioni della chat: la quota dei 30 lavori al giorno riparte da zero, e così anche il limite dei caricamenti dell'ora, la spesa del giorno e le 40 domande.

L'uscita è un riepilogo di conteggi: 35 gruppi, 26 scontrini, 35 offerte e il numero dei gruppi da comprare. Un errore «DEMO_USER_ID» vuol dire che l'UUID non coincide; «non sembra l'account demo» vuol dire che l'utente ha più di 10 gruppi che non vengono dallo scenario: in entrambi i casi non è stato scritto nulla.

Se è davvero la demo, sporcata da scontrini caricati da più persone, il rifiuto riporta il numero dei gruppi estranei e come rilanciare. Prima controlla che il comando sia partito con `railway run`, poi ripeti quel numero:

```bash
railway run sh -c 'uv run python -m spesometro_db.demo "$DEMO_USER_ID" --conferma-estranei 12'
```

Con un numero diverso da quello contato il comando non scrive nulla (ADR 0028, precisazione del 15/12). Lo stesso vale se sulla demo sono stati caricati scontrini o volantini, con `--conferma-caricamenti N`; le due conferme si possono dare insieme (`--conferma-estranei 12 --conferma-caricamenti 3`). Un assistente collegato invece ferma sempre il comando. Chi ha la demo aperta non esce.

## 2. Embedding delle offerte

```bash
railway run uv run python -m spesometro_db.embedding
```

Accoda un `Job` `embedding_offerte` per ogni utente con offerte valide senza vettore; lo esegue il worker dell'app entro qualche secondo. Senza questo passo la ricerca nei volantini della chat non trova le offerte della demo fino al ricalcolo notturno delle 3.

## 3. Controllo

Entra con l'account demo e verifica:

- la home: il titolo con il numero di offerte su ciò che compri e almeno un cartellino «Conviene»;
- `/revisione`: 4 abbinamenti a confidenza media (lenticchie e latte Eurospin, yogurt e prosciutto Coop);
- `/lista`, «Prepara la lista»: Lidl più Eurospin con risparmio di almeno 5 €, Coop scartata sotto soglia; acqua 18 L da Eurospin (le due confezioni dell'offerta), latte sotto i 4 L;
- `/chat`: «A quanto è il latte in offerta da Eurospin questa settimana?» trova l'offerta.

Il copione è coperto da `packages/db/tests/integration/test_demo_copione.py`, compreso il caso del seed del 18/12 letto il 19/12: se un test cambia, si ritocca `spesometro_db.demo.scenario`, non la procedura.

## Prima di una dimostrazione

- Il reseed si fa almeno 45 minuti prima, mai nell'ultima mezz'ora: dopo, si presenta sullo stato che c'è.
- Per provare la sera prima e ripartire dallo stesso stato il giorno dopo, si passa la data della sera con `--oggi AAAA-MM-GG` (caso coperto dal test del copione per un seed del venerdì letto il sabato), poi si rifà il passo 2.
- Gli embedding li calcola Mistral: se la ricerca nei volantini della chat non risponde, non si risemina (i vettori che ci sono resterebbero senza sostituto).
