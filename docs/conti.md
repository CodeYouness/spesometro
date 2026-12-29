# Bloccare ed eliminare un conto

Procedura per togliere l'accesso a una persona o cancellarne il conto (ADR 0045). I comandi girano dalla root del repo, aggiornata a `main`, con `railway run`, che passa le variabili del servizio: mai il `.env` locale.

Serve `OWNER_USER_ID` tra le variabili di Railway: l'UUID del conto del proprietario, che così non si può eliminare per errore. `DEMO_USER_ID` e `CATALOGO_USER_ID` sono protetti allo stesso modo.

## Bloccare e sbloccare

```bash
railway run uv run python -m spesometro_web.conto blocca <uuid>
railway run uv run python -m spesometro_web.conto sblocca <uuid>
```

Il blocco vale subito per gli assistenti collegati, entro un minuto per le pagine ed entro due per le schede aperte. Nessun altro esce. I lavori in coda si chiudono; uno già in esecuzione finisce. Dopo `sblocca` la persona rientra dal login, ricollega gli assistenti e rifà i caricamenti che erano in coda (i loro file si cancellano); pagine di volantino e abbinamenti si riprovano dall'app.

## Eliminare

1. **Guardare.** Senza `--conferma` non cambia nulla. Controlla numero di scontrini, data dell'ultimo e ultimo accesso: sono ciò che fa notare un UUID sbagliato.

   ```bash
   railway run uv run python -m spesometro_web.conto elimina <uuid>
   ```

2. **Backup.** Un run riuscito del workflow `Backup`, lanciato ora: è l'unico modo di tornare indietro.
3. **Primo lancio con la conferma.** Blocca il conto e dice da che ora rilanciare. Fin qui ci si può fermare con `sblocca`.

   ```bash
   railway run uv run python -m spesometro_web.conto elimina <uuid> --conferma <email del conto>
   ```

4. **Secondo lancio, uguale, dopo l'ora indicata.** Cancella file, utente di Supabase Auth e dati, rilegge e dice cosa resta. Se si ferma con un errore, si rilancia: riprende da dov'era. Se risponde che l'utente non c'è più, manca solo la fine: si rilancia con l'UUID come conferma.

L'app deve essere accesa: un lavoro in corso lo chiude il suo worker, e il comando lo aspetta al più 6 minuti.

Un utente che non c'è in Supabase Auth si conferma con l'UUID al posto dell'email.

## Cosa resta

I backup cifrati per 30 giorni, le tracce di LangSmith per 14, i registri tecnici ed eventuali backup propri di Supabase e i registri di Railway fino alla loro scadenza, il file di sessione nel container fino al deploy successivo, ciò che è già stato inviato ai fornitori dei modelli e le offerte di volantini pubblici già copiate ad altri conti.
