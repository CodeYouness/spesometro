# Bloccare ed eliminare un conto

Procedura per togliere l'accesso a una persona o cancellarne il conto (ADR 0045). I comandi girano dalla root del repo, aggiornata a `main`, con `railway run`, che passa le variabili del servizio: mai il `.env` locale.

Serve `OWNER_USER_ID` tra le variabili di Railway: l'UUID del conto del proprietario, che così non si può eliminare per errore. `DEMO_USER_ID` e `CATALOGO_USER_ID` sono protetti allo stesso modo.

## Bloccare e sbloccare

```bash
railway run uv run python -m spesometro_web.conto blocca <uuid>
railway run uv run python -m spesometro_web.conto sblocca <uuid>
```

Il blocco vale subito per gli assistenti collegati, entro un minuto per le pagine ed entro due per le schede aperte. Nessun altro esce. I lavori in coda si chiudono; uno già in esecuzione finisce. Dopo `sblocca` la persona rientra dal login, ricollega gli assistenti e riprova dall'app i lavori fermati.

## Eliminare

1. **Guardare.** Senza `--conferma` non cambia nulla. Controlla numero di scontrini, data dell'ultimo e ultimo accesso: sono ciò che fa notare un UUID sbagliato.

   ```bash
   railway run uv run python -m spesometro_web.conto elimina <uuid>
   ```

2. **Backup.** Un run riuscito del workflow `Backup`, lanciato ora: è l'unico modo di tornare indietro.
3. **Primo lancio con la conferma.** Blocca il conto e dice da che ora rilanciare. Fin qui `sblocca` annulla tutto.

   ```bash
   railway run uv run python -m spesometro_web.conto elimina <uuid> --conferma <email del conto>
   ```

4. **Secondo lancio, uguale, dopo l'ora indicata.** Cancella file, utente di Supabase Auth e dati, rilegge e dice cosa resta. Se si ferma con un errore, si rilancia: riprende da dov'era.

Un utente che non c'è in Supabase Auth si conferma con l'UUID al posto dell'email.

## Cosa resta

I backup cifrati per 30 giorni, le tracce di LangSmith per 14, i registri tecnici di Supabase e Railway fino alla loro scadenza, ciò che è già stato inviato ai fornitori dei modelli e le offerte di volantini pubblici già copiate ad altri conti.
